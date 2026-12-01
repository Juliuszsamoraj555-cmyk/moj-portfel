"""Warstwa łącząca bazę z silnikiem obliczeń."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Account, Category, Instrument, MarketMeta, Transaction, TxType
from . import engine as E
from .marketdata import DbMarketData
from .settings import get_setting

PERIODS = ["1D", "1W", "1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "MAX"]

_cache: dict[tuple, tuple[str, object]] = {}


def period_start(period: str, end: date, first: date) -> date:
    p = period.upper()
    if p == "MAX":
        return first
    if p == "YTD":
        return date(end.year - 1, 12, 31)
    delta = {"1D": timedelta(days=1), "1W": timedelta(days=7)}.get(p)
    if delta:
        return max(end - delta, first)
    months = {"1M": 1, "3M": 3, "6M": 6, "1Y": 12, "3Y": 36, "5Y": 60}[p]
    return max((pd.Timestamp(end) - pd.DateOffset(months=months)).date(), first)


def _version(db: Session) -> str:
    n, mx = db.execute(select(func.count(Transaction.id), func.max(Transaction.id))).one()
    upd = db.scalar(select(func.max(MarketMeta.updated_at)))
    inst_n = db.scalar(select(func.count(Instrument.id)))
    return f"{n}:{mx}:{upd}:{inst_n}:{date.today()}"


class Ctx:
    def __init__(self, db: Session, currency: str | None = None, account_ids: list[int] | None = None,
                 include: dict | None = None, end: date | None = None, fx_constant: bool = False):
        self.db = db
        self.fx_constant = fx_constant
        self.currency = currency or get_setting(db, "display_currency")
        inc = dict(get_setting(db, "include"))
        if include:
            inc.update({k: v for k, v in include.items() if v is not None})
        self.include = inc
        self.account_ids = set(account_ids) if account_ids else None
        self.end = end
        self.today = date.today()
        self.instruments = {i.id: i for i in db.scalars(select(Instrument))}
        self.insts = {
            i.id: E.Inst(i.id, i.symbol, i.currency, i.asset_type, i.multiplier or 1.0, i.name, i.country, i.sector,
                         i.manual_price, i.manual_price_date)
            for i in self.instruments.values()
        }
        self.md = DbMarketData(db, self.instruments)
        self.opts = E.Options(currency=self.currency, include=self.include, account_ids=self.account_ids, end=end,
                                 fx_constant=fx_constant)
        self._val = None

    def txs(self) -> list[E.Tx]:
        rows = self.db.scalars(select(Transaction)).all()
        return [
            E.Tx(id=t.id, account_id=t.account_id, type=t.type, date=t.date, amount=t.amount or 0.0, currency=t.currency,
                 instrument_id=t.instrument_id, quantity=t.quantity, price=t.price, cost_basis=t.cost_basis,
                 group_id=t.group_id, time=t.time)
            for t in rows
        ]

    @property
    def val(self) -> E.Valuation | None:
        if self._val is None:
            key = (self.currency, tuple(sorted(self.include.items())), tuple(sorted(self.account_ids or [])), self.end,
                   self.fx_constant)
            ver = _version(self.db)
            hit = _cache.get(key)
            if hit and hit[0] == ver:
                self._val = hit[1]
            else:
                self._val = E.valuate(self.txs(), self.insts, self.md, self.opts, today=self.today)
                if len(_cache) > 32:
                    _cache.clear()
                _cache[key] = (ver, self._val)
        return self._val


def _f(x):
    if x is None:
        return None
    if isinstance(x, (float, np.floating)) and not np.isfinite(x):
        return None
    return float(x)


def summary(ctx: Ctx, period: str = "MAX", start: date | None = None, end: date | None = None) -> dict:
    val = ctx.val
    if val is None:
        return {"empty": True, "currency": ctx.currency}
    last = val.idx[-1].date()
    end = min(end or last, last)
    first = val.idx[0].date()
    s = start or period_start(period, end, first)
    res = E.period_result(val, s, end)
    day = E.period_result(val, period_start("1D", end, first), end)
    income = {k: _f(v[(v.index > pd.Timestamp(s)) & (v.index <= pd.Timestamp(end))].sum()) for k, v in val.income.items()}
    realized = sum(r["result"] for r in E.realized_report(val, ctx.insts, ctx.currency, start=s + timedelta(days=1)))
    pos = E.positions(val, ctx.insts, ctx.md, ctx.opts, ctx.today)
    unreal = sum(p["unrealized"] for p in pos if not p.get("cfd_excluded"))
    by_period = {}
    for p in PERIODS:
        r = E.period_result(val, period_start(p, end, first), end)
        by_period[p] = {"mwr": _f(r.mwr_period), "twr": _f(r.twr_period), "simple": _f(r.simple), "profit": _f(r.profit),
                        "mwr_annual": _f(r.mwr_annual), "twr_annual": _f(r.twr_annual)}
    return {
        "currency": ctx.currency,
        "include": ctx.include,
        "period": res.as_dict(),
        "value": _f(res.value_end),
        "cash": _f(val.cash.iloc[-1]),
        "invested": _f(val.invested.iloc[-1]),
        "day_change": _f(day.profit),
        "day_change_pct": _f(day.twr_period),
        "income": income,
        "realized": _f(realized),
        "unrealized": _f(unreal),
        "by_period": by_period,
        "issues": val.ledger.issues,
    }


def chart(ctx: Ctx, start: date | None = None, end: date | None = None) -> dict:
    val = ctx.val
    if val is None:
        return {"points": []}
    idx = val.idx
    mask = np.ones(len(idx), dtype=bool)
    if start:
        mask &= idx >= pd.Timestamp(start)
    if end:
        mask &= idx <= pd.Timestamp(end)
    twr = E.twr_index(val)
    profit = val.value - val.invested
    dd = E.drawdown(twr)["series"] if len(twr) else pd.Series(dtype=float)
    pts = []
    for ts in idx[mask]:
        pts.append({
            "date": ts.date().isoformat(),
            "value": _f(val.value.loc[ts]),
            "invested": _f(val.invested.loc[ts]),
            "profit": _f(profit.loc[ts]),
            "twr": _f(twr.loc[ts] - 1) if ts in twr.index else 0.0,
            "drawdown": _f(dd.loc[ts]) if ts in dd.index else 0.0,
        })
    return {"currency": ctx.currency, "points": pts}


def positions(ctx: Ctx) -> dict:
    val = ctx.val
    if val is None:
        return {"positions": [], "cash": []}
    rows = E.positions(val, ctx.insts, ctx.md, ctx.opts, ctx.today)
    for r in rows:
        inst = ctx.instruments[r["instrument_id"]]
        r["yahoo_symbol"] = inst.yahoo_symbol
        r["exchange"] = inst.exchange
        r["price_status"] = ctx.md.price_status(r["instrument_id"])
    # dywidendy per instrument (cały okres)
    div = defaultdict(float)
    for t in ctx.db.scalars(select(Transaction).where(Transaction.type.in_([TxType.DIVIDEND, TxType.WITHHOLDING_TAX]))):
        if t.instrument_id and (ctx.account_ids is None or t.account_id in ctx.account_ids):
            div[t.instrument_id] += t.amount * val.fx.rate(t.currency, ctx.currency, t.date)
    for r in rows:
        r["dividends"] = div.get(r["instrument_id"], 0.0)
    # gotówka per konto i waluta
    cash = defaultdict(float)
    for t in ctx.db.scalars(select(Transaction)):
        if ctx.account_ids is None or t.account_id in ctx.account_ids:
            cash[(t.account_id, t.currency)] += t.amount or 0.0
    accounts = {a.id: a for a in ctx.db.scalars(select(Account))}
    end = val.idx[-1].date()
    cash_rows = [
        {"account_id": a, "account": accounts[a].name, "currency": c, "amount": amt,
         "value": amt * val.fx.rate(c, ctx.currency, end)}
        for (a, c), amt in cash.items() if abs(amt) > 0.005
    ]
    return {"currency": ctx.currency, "positions": rows, "cash": cash_rows, "issues": val.ledger.issues}


def closed(ctx: Ctx) -> dict:
    val = ctx.val
    if val is None:
        return {"rows": []}
    txs = E.filter_txs(ctx.txs(), ctx.opts)
    realized = E.realized_report(val, ctx.insts, ctx.currency)
    cycles = E.position_cycles(txs, realized, ctx.insts, val.fx, ctx.currency)
    return {
        "currency": ctx.currency,
        "positions": [c for c in cycles if not c["open"]],
        "partial": [c for c in cycles if c["open"]],
        "cfd": E.cfd_trades(txs, ctx.insts, val.fx, ctx.currency),
        "rows": realized,
    }


def dividends(ctx: Ctx) -> dict:
    val = ctx.val
    if val is None:
        return {"rows": [], "monthly": {}, "yearly": {}}
    q = select(Transaction).where(Transaction.type.in_([TxType.DIVIDEND, TxType.WITHHOLDING_TAX])).order_by(Transaction.date.desc())
    grouped: dict[tuple, dict] = {}
    for t in ctx.db.scalars(q):
        if ctx.account_ids is not None and t.account_id not in ctx.account_ids:
            continue
        k = (t.date, t.account_id, t.instrument_id)
        g = grouped.setdefault(k, {"date": t.date.isoformat(), "account": t.account.name, "instrument_id": t.instrument_id,
                                   "symbol": t.instrument.symbol if t.instrument else None, "gross": 0.0, "tax": 0.0,
                                   "currency_orig": t.currency, "gross_orig": 0.0})
        v = t.amount * val.fx.rate(t.currency, ctx.currency, t.date)
        if t.type == TxType.DIVIDEND:
            g["gross"] += v
            g["gross_orig"] += t.amount
        else:
            g["tax"] += v
    rows = list(grouped.values())
    monthly, yearly = defaultdict(float), defaultdict(float)
    for r in rows:
        r["net"] = r["gross"] + r["tax"]
        monthly[r["date"][:7]] += r["net"]
        yearly[r["date"][:4]] += r["net"]
    return {"currency": ctx.currency, "rows": rows, "monthly": dict(sorted(monthly.items())), "yearly": dict(sorted(yearly.items()))}


def structure(ctx: Ctx) -> dict:
    p = positions(ctx)
    total = sum(r["value"] for r in p["positions"] if r["asset_type"] != "CFD") + sum(c["value"] for c in p["cash"])
    groups: dict[str, dict[str, float]] = {k: defaultdict(float) for k in ("asset_type", "currency", "country", "sector", "account")}
    accounts = {a.id: a.name for a in ctx.db.scalars(select(Account))}
    for r in p["positions"]:
        if r["asset_type"] == "CFD":
            continue
        groups["asset_type"][r["asset_type"]] += r["value"]
        groups["currency"][r["currency"]] += r["value"]
        groups["country"][r.get("country") or "nieznany"] += r["value"]
        groups["sector"][r.get("sector") or "nieznany"] += r["value"]
    # podział na konta: wartość pozycji per konto liczymy z lotów
    val = ctx.val
    if val is not None:
        end = val.idx[-1].date()
        for (acc, iid), lots in val.ledger.lots.items():
            inst = ctx.insts[iid]
            if inst.asset_type == "CFD":
                continue
            q = sum(l.quantity for l in lots)
            if q > 1e-9:
                groups["account"][accounts.get(acc, str(acc))] += q * float(val.prices[iid].iloc[-1]) * inst.multiplier * val.fx.rate(inst.currency, ctx.currency, end)
    for c in p["cash"]:
        groups["asset_type"]["Gotówka"] += c["value"]
        groups["currency"][c["currency"]] += c["value"]
        groups["account"][c["account"]] += c["value"]
    return {
        "currency": ctx.currency, "total": total,
        "groups": {k: sorted([{"name": n, "value": v, "weight": v / total if total else None} for n, v in g.items()],
                             key=lambda x: -x["value"]) for k, g in groups.items()},
    }


def _benchmark_index(ctx: Ctx, symbol: str) -> pd.Series:
    val = ctx.val
    s, ccy = ctx.md.series_for_symbol(symbol)
    if s.empty:
        return pd.Series(dtype=float)
    s = E.align(s, val.idx)
    # bez efektu walutowego: benchmark w swojej walucie (symulacja kupuje jednostki za PLN po cenie lokalnej,
    # więc jej wartość w PLN zmienia się tylko o zmianę ceny indeksu)
    if ccy and ccy != ctx.currency and not ctx.fx_constant:
        s = s * val.fx.series(ccy, ctx.currency)
    return s


def _method_index(rs: pd.DataFrame, method: str, start: date) -> pd.Series:
    """Ścieżka „1 + skumulowana stopa” wybraną metodą (z punktem startowym 1,0) – podstawa obsunięć."""
    col = {"mwr": "mwr", "simple": "simple"}.get(method, "twr")
    s = (1 + rs[col]).ffill().dropna()
    return pd.concat([pd.Series([1.0], index=[pd.Timestamp(start)]), s])


def _monthly_by_method(value: pd.Series, flows: pd.Series, method: str, start: date, end: date) -> dict:
    """Stopa każdego miesiąca (i roku) liczona wybraną metodą dla tego miesiąca – nie z różnicy skumulowanych stóp."""
    out_m, out_y = {}, {}
    sim = E.Valuation(idx=value.index, value=value, flows=flows, invested=flows.cumsum(), cash=value * 0, prices={},
                      qty=pd.DataFrame(), ledger=None, fx=None, income={})
    key = {"mwr": "mwr_period", "simple": "simple"}.get(method, "twr_period")
    for freq, out in (("ME", out_m), ("YE", out_y)):
        ends = list(pd.date_range(pd.Timestamp(start), pd.Timestamp(end), freq=freq))
        if not ends or ends[-1] < pd.Timestamp(end):
            ends.append(pd.Timestamp(end))
        prev = pd.Timestamp(start)
        for e in ends:
            if e <= prev:
                continue
            r = E.period_result(sim, prev.date(), e.date())
            v = getattr(r, key)
            if v is not None and np.isfinite(v):
                out[f"{e.year}-{e.month:02d}" if freq == "ME" else str(e.year)] = float(v)
            prev = e
    return {"monthly": out_m, "yearly": out_y}


def analysis(ctx: Ctx, start: date | None, end: date | None, benchmarks: list[str], method: str = "mwr") -> dict:
    val = ctx.val
    if val is None:
        return {"empty": True}
    method = method if method in ("mwr", "twr", "simple") else "mwr"
    last = val.idx[-1].date()
    end = min(end or last, last)
    first = val.idx[0].date()
    start = start or first
    twr = E.twr_index(val, start, end)
    twr_full = pd.concat([pd.Series([1.0], index=[pd.Timestamp(start)]), twr])
    rf = float(get_setting(ctx.db, "risk_free_rate"))
    port = E.period_result(val, start, end)
    port_rs = E.return_series(val.value, val.flows, start, end)
    port_path = _method_index(port_rs, method, start)

    main_bench_twr = None
    bench_out = []
    for sym in benchmarks:
        b = _benchmark_index(ctx, sym)
        if b.empty or b.isna().all():
            bench_out.append({"symbol": sym, "error": "Brak danych – odśwież dane rynkowe"})
            continue
        win = b[(b.index > pd.Timestamp(start)) & (b.index <= pd.Timestamp(end))]
        base = float(b.loc[pd.Timestamp(start)]) if pd.Timestamp(start) in b.index else float(win.iloc[0])
        idx = win / base
        if main_bench_twr is None:
            main_bench_twr = idx
        # symulacja: te same przepływy kupują/sprzedają jednostki benchmarku
        units = pd.Series(0.0, index=val.idx)
        v0 = float(val.value.loc[pd.Timestamp(start)])
        units.loc[pd.Timestamp(start)] += v0 / base if base else 0.0
        f = val.flows[(val.flows.index > pd.Timestamp(start)) & (val.flows.index <= pd.Timestamp(end))]
        for ts, a in f.items():
            if abs(a) > 1e-9:
                units.loc[ts] += a / float(b.loc[ts])
        units = units.cumsum()
        sim_value = (units * b).fillna(0.0)
        sim_val = sim_value[(val.idx >= pd.Timestamp(start)) & (val.idx <= pd.Timestamp(end))]
        sim = E.Valuation(idx=val.idx, value=sim_value, flows=val.flows, invested=val.invested, cash=val.cash,
                          prices={}, qty=val.qty, ledger=val.ledger, fx=val.fx, income={})
        sim_res = E.period_result(sim, start, end)
        sim_rs = E.return_series(sim_value, val.flows, start, end)
        b_twr_full = pd.concat([pd.Series([1.0], index=[pd.Timestamp(start)]), idx])
        b_path = b_twr_full if method == "twr" else _method_index(sim_rs, method, start)
        risk = E.statistics(b_twr_full, rf)
        dd = E.drawdown(b_path)
        bench_out.append({
            "symbol": sym,
            "twr": _f(float(idx.iloc[-1]) - 1),
            "mwr": _f(sim_res.mwr_period),
            "mwr_annual": _f(sim_res.mwr_annual),
            "simple": _f(sim_res.simple),
            "simulated_value": _f(float(sim_val.iloc[-1])),
            "simulated_mwr": _f(sim_res.mwr_period),
            "simulated_profit": _f(sim_res.profit),
            "cagr": _f(risk.get("cagr")),
            "volatility": _f(risk.get("volatility")),
            "max_drawdown": _f(dd.get("max_drawdown")),
            "series": [{"date": ts.date().isoformat(), "twr": _f(v - 1), "sim_value": _f(sim_val.get(ts)),
                        "mwr": _f(sim_rs["mwr"].get(ts)), "simple": _f(sim_rs["simple"].get(ts))}
                       for ts, v in idx.items()],
        })

    # ryzyko (zmienność, Sharpe, Sortino, beta) – zawsze z dziennych stóp TWR
    risk = E.statistics(twr_full, rf, main_bench_twr)
    dd = E.drawdown(port_path)
    per = _monthly_by_method(val.value, val.flows, method, start, end)
    m_vals = list(per["monthly"].values())
    days = (pd.Timestamp(end) - pd.Timestamp(start)).days
    total = {"mwr": port.mwr_period, "twr": port.twr_period, "simple": port.simple}[method]
    if method == "mwr":
        annual = port.mwr_annual if days > 365 else None
    else:
        annual = (1 + total) ** (365.0 / days) - 1 if total is not None and days > 365 and total > -1 else None
    stats = {
        "method": method,
        "total_return": _f(total),
        "annual_return": _f(annual),
        "cagr": _f(risk.get("cagr")),
        "volatility": _f(risk.get("volatility")),
        "sharpe": _f(risk.get("sharpe")),
        "sortino": _f(risk.get("sortino")),
        "beta": _f(risk.get("beta")),
        "correlation": _f(risk.get("correlation")),
        "risk_free": rf,
        "max_drawdown": _f(dd.get("max_drawdown")),
        "drawdown_peak": dd.get("peak_date"),
        "drawdown_trough": dd.get("trough_date"),
        "drawdown_recovery": dd.get("recovery_date"),
        "best_month": _f(max(m_vals)) if m_vals else None,
        "worst_month": _f(min(m_vals)) if m_vals else None,
        "positive_months": sum(1 for v in m_vals if v > 0),
        "negative_months": sum(1 for v in m_vals if v < 0),
        "monthly": per["monthly"],
        "yearly": per["yearly"],
    }
    dd_series = dd.get("series", pd.Series(dtype=float))
    return {
        "currency": ctx.currency, "start": start.isoformat(), "end": end.isoformat(), "method": method,
        "fx_constant": ctx.fx_constant,
        "portfolio": {"mwr": _f(port.mwr_period), "mwr_annual": _f(port.mwr_annual), "twr": _f(port.twr_period),
                      "twr_annual": _f(port.twr_annual), "simple": _f(port.simple), "profit": _f(port.profit),
                      "value": _f(port.value_end)},
        "stats": stats,
        "drawdown": [{"date": ts.date().isoformat(), "drawdown": _f(v)} for ts, v in dd_series.items()],
        "series": [{"date": ts.date().isoformat(), "twr": _f(v - 1), "mwr": _f(port_rs["mwr"].get(ts)),
                    "simple": _f(port_rs["simple"].get(ts)), "value": _f(val.value.get(ts))} for ts, v in twr.items()],
        "benchmarks": bench_out,
        "default_method": get_setting(ctx.db, "default_return_method") or "mwr",
    }
