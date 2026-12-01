"""Silnik obliczeń portfela – czyste funkcje, bez zależności od bazy danych.

Zasady obliczeń opisano w docs/requirements.md (sekcja 5). Każda zmiana tutaj wymaga aktualizacji tego dokumentu i testów.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Protocol

import numpy as np
import pandas as pd

from ..models import AssetType, Category, TxType

EPS = 1e-9


# ---------------------------------------------------------------- dane wejściowe


@dataclass
class Tx:
    id: int
    account_id: int
    type: str
    date: date
    amount: float
    currency: str
    instrument_id: int | None = None
    quantity: float | None = None
    price: float | None = None
    cost_basis: float | None = None
    group_id: str | None = None
    time: datetime | None = None


@dataclass
class Inst:
    id: int
    symbol: str
    currency: str
    asset_type: str = AssetType.STOCK
    multiplier: float = 1.0
    name: str | None = None
    country: str | None = None
    sector: str | None = None
    manual_price: float | None = None
    manual_price_date: date | None = None


class MarketData(Protocol):
    def price_series(self, instrument_id: int) -> pd.Series:
        """Dzienne ceny zamknięcia (niekorygowane o splity i dywidendy) w walucie instrumentu, indeks: date."""

    def last_price(self, instrument_id: int) -> tuple[float | None, float | None]:
        """(ostatnia cena, poprzednie zamknięcie) w walucie instrumentu."""

    def fx_series(self, from_ccy: str, to_ccy: str) -> pd.Series:
        """Dzienny kurs from→to (1 from = x to), indeks: date."""


@dataclass
class Options:
    currency: str = "PLN"
    include: dict[str, bool] = field(
        default_factory=lambda: {Category.DIVIDENDS: True, Category.INTEREST: True, Category.FEES: True, Category.CFD: True}
    )
    account_ids: set[int] | None = None  # None = wszystkie
    end: date | None = None
    fx_constant: bool = False  # True = kursy walut zamrożone (ostatni kurs) – wynik bez efektu walutowego


# ---------------------------------------------------------------- pomocnicze


def _sort_key(t: Tx):
    # w obrębie dnia: najpierw zdarzenia korporacyjne i transfery papierów, potem kupna, potem sprzedaże
    order = {
        TxType.CORPORATE_ACTION: 0,
        TxType.SECURITY_IN: 1,
        TxType.BUY: 2,
        TxType.CFD_OPEN: 2,
        TxType.SELL: 3,
        TxType.SECURITY_OUT: 3,
        TxType.CFD_CLOSE: 3,
    }.get(t.type, 1)
    return (t.date, t.time or datetime.combine(t.date, datetime.min.time()), order, t.id)


def daily_index(start: date, end: date) -> pd.DatetimeIndex:
    return pd.date_range(pd.Timestamp(start), pd.Timestamp(end), freq="D")


def align(series: pd.Series, idx: pd.DatetimeIndex, fallback: float | None = None) -> pd.Series:
    """Wyrównuje serię do indeksu dziennego: forward-fill, a przed pierwszą obserwacją – back-fill."""
    if series is None or series.empty:
        return pd.Series(fallback if fallback is not None else np.nan, index=idx, dtype=float)
    s = series.copy()
    s.index = pd.to_datetime(s.index)
    s = s[~s.index.duplicated(keep="last")].sort_index()
    s = s.reindex(s.index.union(idx)).ffill().bfill().reindex(idx)
    return s.astype(float)


class FxCache:
    def __init__(self, md: MarketData, idx: pd.DatetimeIndex, constant: bool = False):
        self.md, self.idx, self._c, self.constant = md, idx, {}, constant

    def series(self, frm: str, to: str) -> pd.Series:
        if frm == to:
            return pd.Series(1.0, index=self.idx)
        key = (frm, to)
        if key not in self._c:
            s = align(self.md.fx_series(frm, to), self.idx)
            if s.isna().any():
                raise MissingDataError(f"Brak kursu walutowego {frm}/{to}")
            if self.constant:
                s = pd.Series(float(s.iloc[-1]), index=self.idx)
            self._c[key] = s
        return self._c[key]

    def rate(self, frm: str, to: str, d: date) -> float:
        if frm == to:
            return 1.0
        s = self.series(frm, to)
        ts = pd.Timestamp(d)
        if ts < s.index[0]:
            return float(s.iloc[0])
        if ts > s.index[-1]:
            return float(s.iloc[-1])
        return float(s.loc[ts])


class MissingDataError(Exception):
    pass


# ---------------------------------------------------------------- loty FIFO


@dataclass
class Lot:
    account_id: int
    instrument_id: int
    quantity: float
    cost: float  # koszt w walucie cost_ccy (z prowizją), proporcjonalny do quantity
    cost_ccy: str
    date: date
    cost_known: bool = True


@dataclass
class Realized:
    account_id: int
    instrument_id: int
    date: date
    quantity: float
    proceeds: float
    proceeds_ccy: str
    lots: list[Lot]  # zużyte części lotów (z kosztem)


@dataclass
class LedgerResult:
    lots: dict[tuple[int, int], deque]  # (konto, instrument) -> loty
    realized: list[Realized]
    issues: list[str]
    cfd_positions: list[dict]  # {account_id, instrument_id, quantity, open_price, open_date, close_date}


def run_ledger(txs: list[Tx], insts: dict[int, Inst]) -> LedgerResult:
    """Przetwarza operacje chronologicznie i buduje loty FIFO per konto i instrument."""
    lots: dict[tuple[int, int], deque] = defaultdict(deque)
    realized: list[Realized] = []
    issues: list[str] = []
    cfd_open: dict[str, dict] = {}
    cfd_positions: list[dict] = []

    ordered = sorted(txs, key=_sort_key)
    processed_groups: set[str] = set()

    for t in ordered:
        if t.type == TxType.CORPORATE_ACTION:
            gid = t.group_id or f"ca-{t.id}"
            if gid in processed_groups:
                continue
            processed_groups.add(gid)
            group = [x for x in ordered if x.type == TxType.CORPORATE_ACTION and (x.group_id or f"ca-{x.id}") == gid]
            _apply_corporate_action(group, lots, issues)
            continue

        if t.type in (TxType.CFD_OPEN, TxType.CFD_CLOSE):
            key = t.group_id or f"cfd-{t.id}"
            if t.type == TxType.CFD_OPEN:
                cfd_open[key] = {
                    "account_id": t.account_id,
                    "instrument_id": t.instrument_id,
                    "quantity": t.quantity or 0.0,
                    "open_price": t.price or 0.0,
                    "open_date": t.date,
                    "close_date": None,
                }
                cfd_positions.append(cfd_open[key])
            else:
                pos = cfd_open.pop(key, None)
                if pos is None:
                    issues.append(f"Zamknięcie CFD bez otwarcia (pozycja {key}, {t.date})")
                else:
                    pos["close_date"] = t.date
            continue

        if t.instrument_id is None or t.type not in TxType.POSITION_TYPES:
            continue
        key = (t.account_id, t.instrument_id)
        q = abs(t.quantity or 0.0)
        if q < EPS:
            issues.append(f"Operacja {t.type} z zerową ilością (id {t.id}, {t.date})")
            continue

        if t.type == TxType.BUY:
            lots[key].append(Lot(t.account_id, t.instrument_id, q, abs(t.amount), t.currency, t.date))
        elif t.type == TxType.SECURITY_IN:
            known = t.cost_basis is not None
            lots[key].append(
                Lot(t.account_id, t.instrument_id, q, abs(t.cost_basis or 0.0), t.currency, t.date, cost_known=known)
            )
        elif t.type in (TxType.SELL, TxType.SECURITY_OUT):
            used = _take_fifo(lots[key], q)
            have = sum(l.quantity for l in used)
            if have + 1e-6 < q:
                sym = insts[t.instrument_id].symbol if t.instrument_id in insts else t.instrument_id
                issues.append(
                    f"Sprzedaż {q:g} {sym} {t.date} przekracza posiadaną ilość ({have:g}) na koncie {t.account_id}"
                )
            if t.type == TxType.SELL:
                realized.append(Realized(t.account_id, t.instrument_id, t.date, q, abs(t.amount), t.currency, used))

    return LedgerResult(lots=lots, realized=realized, issues=issues, cfd_positions=cfd_positions)


def _take_fifo(queue: deque, qty: float) -> list[Lot]:
    used: list[Lot] = []
    remaining = qty
    while remaining > EPS and queue:
        lot = queue[0]
        if lot.quantity <= remaining + EPS:
            used.append(queue.popleft())
            remaining -= lot.quantity
        else:
            frac = remaining / lot.quantity
            part = Lot(lot.account_id, lot.instrument_id, remaining, lot.cost * frac, lot.cost_ccy, lot.date, lot.cost_known)
            lot.cost -= part.cost
            lot.quantity -= remaining
            used.append(part)
            remaining = 0.0
    return used


def _apply_corporate_action(group: list[Tx], lots, issues: list[str]):
    """Zdarzenie korporacyjne: ujemne ilości = papiery zabrane, dodatnie = przyznane.

    - jeden instrument (split / scalenie): ilości lotów skalowane, koszt i daty bez zmian,
    - różne instrumenty (zmiana tickera, fuzja): loty przenoszone na nowy instrument proporcjonalnie do ilości,
    - tylko przyznanie nowego instrumentu (spin-off): nowy lot z zerowym kosztem (uproszczenie, oznaczane jako problem).
    """
    by_acc: dict[int, list[Tx]] = defaultdict(list)
    for t in group:
        by_acc[t.account_id].append(t)
    for acc, items in by_acc.items():
        net: dict[int, float] = defaultdict(float)
        for t in items:
            if t.instrument_id is not None:
                net[t.instrument_id] += t.quantity or 0.0
        removed = {i: -q for i, q in net.items() if q < -EPS}
        added = {i: q for i, q in net.items() if q > EPS}
        instruments = {t.instrument_id for t in items if t.instrument_id is not None}
        d = items[0].date

        if len(instruments) == 1:
            iid = next(iter(instruments))
            queue = lots[(acc, iid)]
            held = sum(l.quantity for l in queue)
            if held < EPS:
                issues.append(f"Zdarzenie korporacyjne {d} dla instrumentu {iid} bez posiadanej pozycji")
                continue
            ratio = (held + net[iid]) / held
            for l in queue:
                l.quantity *= ratio
            continue

        taken: list[Lot] = []
        removed_total = 0.0
        for iid, q in removed.items():
            used = _take_fifo(lots[(acc, iid)], q)
            if sum(l.quantity for l in used) + 1e-6 < q:
                issues.append(f"Zdarzenie korporacyjne {d}: zabrano więcej papierów niż posiadano (instrument {iid})")
            taken.extend(used)
            removed_total += q
        added_total = sum(added.values())
        if not added:
            continue
        if not taken:
            for iid, q in added.items():
                lots[(acc, iid)].append(Lot(acc, iid, q, 0.0, "PLN", d, cost_known=False))
                issues.append(f"Zdarzenie korporacyjne {d}: przyznano instrument {iid} bez kosztu (spin-off?) – sprawdź")
            continue
        for iid, q in added.items():
            share = q / added_total
            for l in taken:
                lots[(acc, iid)].append(
                    Lot(acc, iid, l.quantity * share * (added_total / removed_total), l.cost * share, l.cost_ccy, l.date, l.cost_known)
                )
        for q_l in lots.values():
            q_l_sorted = sorted(q_l, key=lambda x: x.date)
            q_l.clear()
            q_l.extend(q_l_sorted)


# ---------------------------------------------------------------- wycena dzienna


@dataclass
class Valuation:
    idx: pd.DatetimeIndex
    value: pd.Series  # wartość portfela (koniec dnia) w walucie prezentacji
    flows: pd.Series  # przepływy zewnętrzne (wpłata > 0)
    invested: pd.Series  # skumulowane przepływy
    cash: pd.Series
    prices: dict[int, pd.Series]
    qty: pd.DataFrame  # ilości (wszystkie wybrane konta) per instrument
    ledger: LedgerResult
    fx: FxCache
    income: dict[str, pd.Series]  # dzienne kwoty per kategoria (w walucie prezentacji)


def filter_txs(txs: list[Tx], opts: Options) -> list[Tx]:
    out = [t for t in txs if opts.account_ids is None or t.account_id in opts.account_ids]
    if opts.end:
        out = [t for t in out if t.date <= opts.end]
    return out


def build_price_map(insts: dict[int, Inst], txs: list[Tx], md: MarketData, idx: pd.DatetimeIndex, today: date) -> dict[int, pd.Series]:
    """Ceny dzienne per instrument. Brak notowań uzupełniamy cenami z transakcji i ceną ręczną."""
    out: dict[int, pd.Series] = {}
    used = {t.instrument_id for t in txs if t.instrument_id is not None}
    for iid in used:
        inst = insts[iid]
        market = md.price_series(iid)
        market = market.copy() if market is not None else pd.Series(dtype=float)
        if not market.empty:
            market.index = pd.to_datetime(market.index)
        extra = {}
        for t in txs:
            if t.instrument_id == iid and t.price and t.type in (TxType.BUY, TxType.SELL, TxType.CFD_OPEN):
                ts = pd.Timestamp(t.date)
                if market.empty or ts not in market.index:
                    extra[ts] = t.price
        if inst.manual_price is not None:
            extra[pd.Timestamp(inst.manual_price_date or today)] = inst.manual_price
        last, _prev = md.last_price(iid)
        if last is not None:
            market.loc[pd.Timestamp(today)] = last
        if extra:
            # cena rynkowa ma pierwszeństwo; transakcyjna tylko tam, gdzie brak notowań
            extra_s = pd.Series(extra, dtype=float)
            if not market.empty:
                extra_s = extra_s[~extra_s.index.isin(market.index)]
            market = pd.concat([market, extra_s]).sort_index()
        out[iid] = align(market, idx)
    return out


def valuate(txs_all: list[Tx], insts: dict[int, Inst], md: MarketData, opts: Options, today: date | None = None) -> Valuation | None:
    today = today or date.today()
    end = opts.end or today
    txs = filter_txs(txs_all, opts)
    if not txs:
        return None
    start = min(t.date for t in txs) - timedelta(days=1)
    idx = daily_index(start, end)
    fx = FxCache(md, idx)
    ccy = opts.currency
    include = opts.include
    ledger = run_ledger(txs, insts)
    prices = build_price_map(insts, txs, md, idx, today)

    # --- ilości instrumentów (z wyłączeniem CFD, które wyceniamy osobno)
    qty_changes: dict[int, pd.Series] = {}
    for t in txs:
        if t.instrument_id is None or t.type not in TxType.POSITION_TYPES:
            continue
        sign = {TxType.BUY: 1, TxType.SECURITY_IN: 1, TxType.SELL: -1, TxType.SECURITY_OUT: -1}.get(t.type)
        q = abs(t.quantity or 0.0) * sign if sign else (t.quantity or 0.0)
        s = qty_changes.setdefault(t.instrument_id, pd.Series(0.0, index=idx))
        s.loc[pd.Timestamp(t.date)] += q
    qty = pd.DataFrame({iid: s.cumsum() for iid, s in qty_changes.items()}, index=idx)
    qty = qty.where(qty.abs() > 1e-7, 0.0)

    # składniki wartości w walutach lokalnych – potrzebne też do trybu „bez efektu walutowego”
    local: dict[str, pd.Series] = defaultdict(lambda: pd.Series(0.0, index=idx))
    value = pd.Series(0.0, index=idx)
    for iid in qty.columns:
        inst = insts[iid]
        if inst.asset_type == AssetType.CFD:
            continue
        rate = fx.series(inst.currency, ccy)
        loc = qty[iid] * prices[iid] * inst.multiplier
        local[inst.currency] = local[inst.currency] + loc
        value += loc * rate

    # --- CFD: niezrealizowany wynik otwartych pozycji
    cfd_unrealized = pd.Series(0.0, index=idx)
    for pos in ledger.cfd_positions:
        iid = pos["instrument_id"]
        inst = insts[iid]
        p = prices.get(iid)
        if p is None:
            continue
        mask = (idx >= pd.Timestamp(pos["open_date"])) & (
            idx < pd.Timestamp(pos["close_date"]) if pos["close_date"] else True
        )
        pnl_loc = (pos["quantity"] * (p - pos["open_price"]) * inst.multiplier).where(mask, 0.0)
        cfd_unrealized += pnl_loc * fx.series(inst.currency, ccy)
        if include.get(Category.CFD, True):
            local[inst.currency] = local[inst.currency] + pnl_loc
    if include.get(Category.CFD, True):
        value += cfd_unrealized

    # --- gotówka i przepływy
    # gotówkę trzymamy w walutach oryginalnych i wyceniamy po kursie z KAŻDEGO dnia (saldo × kurs dnia),
    # a przepływy i dochody – po kursie z dnia operacji
    cash_native: dict[str, pd.Series] = {}
    flows = pd.Series(0.0, index=idx)
    income: dict[str, pd.Series] = {c: pd.Series(0.0, index=idx) for c in (Category.DIVIDENDS, Category.INTEREST, Category.FEES, Category.CFD)}
    for t in txs:
        ts = pd.Timestamp(t.date)
        amt = t.amount * fx.rate(t.currency, ccy, t.date) if t.amount else 0.0
        if t.amount:
            cash_native.setdefault(t.currency, pd.Series(0.0, index=idx)).loc[ts] += t.amount
        if t.type in TxType.EXTERNAL_FLOWS:
            flows.loc[ts] += amt
        cat = Category.BY_TYPE.get(t.type)
        if cat:
            income[cat].loc[ts] += amt
            if not include.get(cat, True):
                flows.loc[ts] += amt  # wyłączona kategoria = przepływ zewnętrzny
        if t.type in (TxType.SECURITY_IN, TxType.SECURITY_OUT) and t.instrument_id is not None:
            inst = insts[t.instrument_id]
            px = float(prices[t.instrument_id].loc[ts])
            mv = abs(t.quantity or 0) * px * inst.multiplier * fx.rate(inst.currency, ccy, t.date)
            flows.loc[ts] += mv if t.type == TxType.SECURITY_IN else -mv
    cash = pd.Series(0.0, index=idx)
    for c, s_native in cash_native.items():
        bal = s_native.cumsum()
        bal = bal.where(bal.abs() > 1e-6, 0.0)  # resztki rzędu 1e-9 z przewalutowań IBKR
        cash += bal * fx.series(c, ccy)
        local[c] = local[c] + bal
    value += cash

    if opts.fx_constant:
        # „bez efektu walutowego”: stopa dnia t liczona przy kursach z dnia t−1 (zmiana kursu w dniu t pominięta),
        # dni łączone w ciąg; z tych stóp i rzeczywistych przepływów budujemy syntetyczną ścieżkę wartości
        v_lag = pd.Series(0.0, index=idx)
        for c, comp in local.items():
            v_lag += comp * fx.series(c, ccy).shift(1).bfill()
        r = v_lag / (value.shift(1) + flows) - 1.0
        r[(value.shift(1) + flows <= 1e-6) | value.shift(1).isna()] = np.nan
        w = np.zeros(len(idx))
        for k in range(len(idx)):
            prev = w[k - 1] if k else 0.0
            base = prev + float(flows.iloc[k])
            rk = r.iloc[k]
            w[k] = base * (1 + rk) if np.isfinite(rk) else float(value.iloc[k])
        value = pd.Series(w, index=idx)

    return Valuation(
        idx=idx, value=value, flows=flows, invested=flows.cumsum(), cash=cash, prices=prices, qty=qty,
        ledger=ledger, fx=fx, income=income,
    )


# ---------------------------------------------------------------- stopy zwrotu


def irr_daily(cashflows: list[tuple[date, float]]) -> tuple[float, date] | None:
    """Ciągła dzienna stopa g spełniająca Σ a_i·exp(-g·t_i) = 0 (t_i w dniach od pierwszego przepływu).

    Konwencja: wpłaty inwestora < 0, wartość końcowa > 0. Liczenie na g (a nie na stopie rocznej) jest stabilne
    także dla krótkich okresów z dużą zmianą wartości. Zwraca (g, data pierwszego przepływu) albo None.
    """
    cfs = [(d, a) for d, a in cashflows if abs(a) > 1e-9]
    if len(cfs) < 2 or all(a >= 0 for _, a in cfs) or all(a <= 0 for _, a in cfs):
        return None
    d0 = min(d for d, _ in cfs)
    t = np.array([(d - d0).days for d, _ in cfs], dtype=float)
    a = np.array([x for _, x in cfs], dtype=float)
    horizon = max(t.max(), 1.0)

    def npv(g: float) -> float:
        with np.errstate(over="ignore", under="ignore"):
            return float(np.sum(a * np.exp(-g * t)))

    bound = 1.0 / horizon
    lo, hi = -bound, bound
    f_lo, f_hi = npv(lo), npv(hi)
    while f_lo * f_hi > 0 and bound < 700.0 / horizon:
        bound *= 2
        lo, hi = -bound, bound
        f_lo, f_hi = npv(lo), npv(hi)
    if f_lo * f_hi > 0 or not np.isfinite(f_lo * f_hi):
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        f_mid = npv(mid)
        if f_mid == 0 or (hi - lo) < 1e-15:
            break
        if f_lo * f_mid < 0:
            hi = mid
        else:
            lo, f_lo = mid, f_mid
    return (lo + hi) / 2, d0


def xirr(cashflows: list[tuple[date, float]]) -> float | None:
    """Roczna stopa IRR (XIRR, rok = 365 dni)."""
    r = irr_daily(cashflows)
    return float(np.expm1(r[0] * 365)) if r else None


@dataclass
class PeriodResult:
    start: date
    end: date
    days: int
    value_start: float
    value_end: float
    net_flows: float
    profit: float
    simple: float | None
    mwr_period: float | None
    mwr_annual: float | None
    twr_period: float | None
    twr_annual: float | None

    def as_dict(self):
        return {k: (v.isoformat() if isinstance(v, date) else v) for k, v in self.__dict__.items()}


def twr_daily(value: pd.Series, flows: pd.Series) -> pd.Series:
    """Dzienne stopy TWR: r(t) = V(t) / (V(t-1) + F(t)) - 1 (przepływ na początek dnia)."""
    prev = value.shift(1)
    denom = prev + flows
    r = value / denom - 1.0
    r[(denom <= 1e-6) | prev.isna()] = 0.0
    return r.fillna(0.0)


def period_result(val: Valuation, start: date, end: date) -> PeriodResult:
    v, f = val.value, val.flows
    s_ts, e_ts = pd.Timestamp(start), pd.Timestamp(end)
    s_ts = max(s_ts, v.index[0])
    e_ts = min(e_ts, v.index[-1])
    v_start = float(v.loc[s_ts])
    v_end = float(v.loc[e_ts])
    window = (f.index > s_ts) & (f.index <= e_ts)
    period_flows = f[window]
    net = float(period_flows.sum())
    profit = v_end - v_start - net
    base = v_start + net
    simple = profit / base if base > 1e-6 else None
    days = (e_ts - s_ts).days

    cfs = [(s_ts.date(), -v_start)] + [(ts.date(), -a) for ts, a in period_flows.items() if abs(a) > 1e-9] + [(e_ts.date(), v_end)]
    irr = irr_daily(cfs)
    mwr_period = mwr_annual = None
    if irr is not None:
        g, first = irr
        # stopa za okres liczona od pierwszego przepływu (gdy V(t0) = 0, kapitał pracuje dopiero od wpłaty)
        mwr_period = float(np.expm1(g * (e_ts.date() - first).days))
        mwr_annual = float(np.expm1(g * 365))

    r = twr_daily(v, f)[window]
    twr_p = float(np.prod(1 + r.values) - 1) if len(r) else None
    twr_a = (1 + twr_p) ** (365.0 / days) - 1 if twr_p is not None and days > 365 else None

    return PeriodResult(
        start=s_ts.date(), end=e_ts.date(), days=days, value_start=v_start, value_end=v_end, net_flows=net,
        profit=profit, simple=simple, mwr_period=mwr_period, mwr_annual=mwr_annual if days > 365 else None,
        twr_period=twr_p, twr_annual=twr_a,
    )


def twr_index(val: Valuation, start: date | None = None, end: date | None = None) -> pd.Series:
    r = twr_daily(val.value, val.flows)
    if start:
        r = r[r.index > pd.Timestamp(start)]
    if end:
        r = r[r.index <= pd.Timestamp(end)]
    return (1 + r).cumprod()


# ---------------------------------------------------------------- statystyki


def drawdown(index: pd.Series) -> dict:
    if index.empty:
        return {"max_drawdown": None}
    peak = index.cummax()
    dd = index / peak - 1
    trough = dd.idxmin()
    max_dd = float(dd.min())
    peak_date = index[:trough].idxmax()
    after = index[trough:]
    rec = after[after >= index[peak_date]]
    return {
        "max_drawdown": max_dd,
        "peak_date": peak_date.date().isoformat(),
        "trough_date": trough.date().isoformat(),
        "recovery_date": rec.index[0].date().isoformat() if len(rec) else None,
        "series": dd,
    }


def monthly_returns(index: pd.Series) -> pd.Series:
    """Miesięczne stopy z indeksu; pierwszy miesiąc liczony od pierwszej obserwacji."""
    monthly = index.resample("ME").last()
    prev = monthly.shift(1)
    prev.iloc[0] = index.iloc[0]
    return (monthly / prev - 1).dropna()


def statistics(index: pd.Series, risk_free: float = 0.04, bench_index: pd.Series | None = None) -> dict:
    """Statystyki na dziennym indeksie TWR (dni robocze, 252 dni w roku)."""
    if index is None or len(index) < 3:
        return {}
    bidx = index[index.index.dayofweek < 5]
    r = bidx.pct_change().dropna()
    days = (index.index[-1] - index.index[0]).days
    total = float(index.iloc[-1] / index.iloc[0] - 1)
    cagr = (1 + total) ** (365.0 / days) - 1 if days > 0 else None
    vol = float(r.std(ddof=1) * np.sqrt(252)) if len(r) > 1 else None
    rf_d = (1 + risk_free) ** (1 / 252) - 1
    excess = r - rf_d
    sharpe = float(excess.mean() / r.std(ddof=1) * np.sqrt(252)) if len(r) > 1 and r.std(ddof=1) > 0 else None
    downside = np.sqrt(np.mean(np.minimum(excess, 0) ** 2))
    sortino = float(excess.mean() / downside * np.sqrt(252)) if downside > 0 else None
    m_ret = monthly_returns(index)
    dd = drawdown(index)
    out = {
        "total_return": total,
        "cagr": cagr,
        "volatility": vol,
        "sharpe": sharpe,
        "sortino": sortino,
        "max_drawdown": dd.get("max_drawdown"),
        "drawdown_peak": dd.get("peak_date"),
        "drawdown_trough": dd.get("trough_date"),
        "drawdown_recovery": dd.get("recovery_date"),
        "best_month": float(m_ret.max()) if len(m_ret) else None,
        "worst_month": float(m_ret.min()) if len(m_ret) else None,
        "positive_months": int((m_ret > 0).sum()),
        "negative_months": int((m_ret < 0).sum()),
        "monthly": {f"{ts.year}-{ts.month:02d}": float(v) for ts, v in m_ret.items()},
        "risk_free": risk_free,
    }
    if bench_index is not None and len(bench_index) > 3:
        b = bench_index.reindex(index.index).ffill()
        b = b[b.index.dayofweek < 5].pct_change().dropna()
        joined = pd.concat([r, b], axis=1, join="inner").dropna()
        if len(joined) > 3 and joined.iloc[:, 1].var() > 0:
            cov = np.cov(joined.iloc[:, 0], joined.iloc[:, 1])
            out["beta"] = float(cov[0, 1] / cov[1, 1])
            out["correlation"] = float(joined.corr().iloc[0, 1])
    return out


# ---------------------------------------------------------------- pozycje


def positions(val: Valuation, insts: dict[int, Inst], md: MarketData, opts: Options, today: date) -> list[dict]:
    ccy = opts.currency
    fx = val.fx
    end = val.idx[-1].date()
    agg: dict[int, dict] = {}
    for (acc, iid), queue in val.ledger.lots.items():
        for lot in queue:
            if lot.quantity < 1e-9:
                continue
            inst = insts[iid]
            a = agg.setdefault(iid, {"qty": 0.0, "cost_disp": 0.0, "cost_inst": 0.0, "accounts": set(), "cost_unknown": False})
            a["qty"] += lot.quantity
            a["accounts"].add(acc)
            a["cost_disp"] += lot.cost * fx.rate(lot.cost_ccy, ccy, lot.date)
            a["cost_inst"] += lot.cost * fx.rate(lot.cost_ccy, inst.currency, lot.date)
            a["cost_unknown"] |= not lot.cost_known

    rows = []
    for iid, a in agg.items():
        inst = insts[iid]
        price = float(val.prices[iid].iloc[-1])
        last, prev_close = md.last_price(iid)
        if end != today:
            prev_close = None
        rate_now = fx.rate(inst.currency, ccy, end)
        value = a["qty"] * price * inst.multiplier * rate_now
        unreal = value - a["cost_disp"]
        avg_inst = a["cost_inst"] / (a["qty"] * inst.multiplier) if a["qty"] else None
        price_effect = a["qty"] * inst.multiplier * (price - avg_inst) * rate_now if avg_inst is not None else None
        rows.append({
            "instrument_id": iid,
            "symbol": inst.symbol,
            "name": inst.name,
            "asset_type": inst.asset_type,
            "currency": inst.currency,
            "country": inst.country,
            "sector": inst.sector,
            "accounts": sorted(a["accounts"]),
            "quantity": a["qty"],
            "price": price,
            "avg_cost_instrument_ccy": avg_inst,
            "avg_cost": a["cost_disp"] / a["qty"] if a["qty"] else None,
            "cost": a["cost_disp"],
            "value": value,
            "unrealized": unreal,
            "unrealized_pct": unreal / a["cost_disp"] if a["cost_disp"] > 1e-9 else None,
            "price_effect": price_effect,
            "fx_effect": unreal - price_effect if price_effect is not None else None,
            "day_change_pct": (price / prev_close - 1) if prev_close else None,
            "day_change": (a["qty"] * (price - prev_close) * inst.multiplier * rate_now) if prev_close else None,
            "cost_unknown": a["cost_unknown"],
        })

    for pos in val.ledger.cfd_positions:
        if pos["close_date"] is not None:
            continue
        iid = pos["instrument_id"]
        inst = insts[iid]
        price = float(val.prices[iid].iloc[-1])
        pnl = pos["quantity"] * (price - pos["open_price"]) * inst.multiplier * fx.rate(inst.currency, ccy, end)
        rows.append({
            "instrument_id": iid, "symbol": inst.symbol, "name": inst.name, "asset_type": AssetType.CFD,
            "currency": inst.currency, "country": inst.country, "sector": inst.sector, "accounts": [pos["account_id"]],
            "quantity": pos["quantity"], "price": price, "avg_cost_instrument_ccy": pos["open_price"], "avg_cost": None,
            "cost": 0.0, "value": pnl if opts.include.get(Category.CFD, True) else 0.0, "unrealized": pnl,
            "unrealized_pct": None, "price_effect": None, "fx_effect": None, "day_change_pct": None, "day_change": None,
            "cost_unknown": False, "cfd_excluded": not opts.include.get(Category.CFD, True),
        })

    total = sum(r["value"] for r in rows) + float(val.cash.iloc[-1])
    for r in rows:
        r["weight"] = r["value"] / total if total else None
    rows.sort(key=lambda r: -r["value"])
    return rows


def realized_report(val: Valuation, insts: dict[int, Inst], ccy: str, start: date | None = None) -> list[dict]:
    fx = val.fx
    out = []
    for r in val.ledger.realized:
        if start and r.date < start:
            continue
        proceeds = r.proceeds * fx.rate(r.proceeds_ccy, ccy, r.date)
        cost = sum(l.cost * fx.rate(l.cost_ccy, ccy, l.date) for l in r.lots)
        inst = insts[r.instrument_id]
        out.append({
            "date": r.date.isoformat(),
            "account_id": r.account_id,
            "instrument_id": r.instrument_id,
            "symbol": inst.symbol,
            "name": inst.name,
            "quantity": r.quantity,
            "proceeds": proceeds,
            "cost": cost,
            "result": proceeds - cost,
            "result_pct": (proceeds - cost) / cost if cost > 1e-9 else None,
            "first_buy": min((l.date for l in r.lots), default=r.date).isoformat(),
            "cost_unknown": any(not l.cost_known for l in r.lots),
        })
    out.sort(key=lambda x: x["date"], reverse=True)
    return out


# ---------------------------------------------------------------- pozycje jako okresy posiadania


def position_cycles(txs: list[Tx], realized_rows: list[dict], insts: dict[int, Inst], fx: FxCache, ccy: str) -> list[dict]:
    """Grupuje sprzedaże w „pozycje”: okres, w którym łączna ilość instrumentu (na wybranych kontach) była > 0.

    Dokupienia w trakcie należą do tej samej pozycji; ponowny zakup po sprzedaży całości otwiera nową.
    Koszt sprzedanych akcji pozostaje liczony FIFO per konto (realized_rows) – zmienia się tylko grupowanie.
    """
    sign = {TxType.BUY: 1, TxType.SECURITY_IN: 1, TxType.SELL: -1, TxType.SECURITY_OUT: -1}
    by_inst: dict[int, list[Tx]] = defaultdict(list)
    for t in txs:
        if t.instrument_id is not None and (t.type in sign or t.type == TxType.CORPORATE_ACTION):
            by_inst[t.instrument_id].append(t)

    cycles: dict[int, list[dict]] = {}
    for iid, items in by_inst.items():
        qty, cur, out = 0.0, None, []
        peak = 0.0
        for t in sorted(items, key=_sort_key):
            q = sign[t.type] * abs(t.quantity or 0) if t.type in sign else (t.quantity or 0)
            before = qty
            qty += q
            peak = max(peak, qty)
            if before <= 1e-9 and qty > 1e-9:
                cur = {"start": t.date, "end": None, "bought": 0.0, "sold": 0.0}
                out.append(cur)
            if cur is not None:
                if t.type in (TxType.BUY, TxType.SECURITY_IN):
                    cur["bought"] += abs(t.quantity or 0)
                elif t.type in (TxType.SELL, TxType.SECURITY_OUT):
                    cur["sold"] += abs(t.quantity or 0)
            if cur is not None and qty <= max(1e-6, 1e-7 * peak):
                cur["end"] = t.date
                qty, cur, peak = 0.0, None, 0.0
        cycles[iid] = out

    def find(iid: int, d: date, allow_after_end: int = 0):
        best = None
        for c in cycles.get(iid, []):
            if c["start"] <= d and (c["end"] is None or d <= c["end"] + timedelta(days=allow_after_end)):
                return c
            if c["start"] <= d:
                best = c
        return best

    for c_list in cycles.values():
        for c in c_list:
            c.update(proceeds=0.0, cost=0.0, sells=[], dividends=0.0, cost_unknown=False)
    for r in realized_rows:
        c = find(r["instrument_id"], date.fromisoformat(r["date"]))
        if c is None:
            continue
        c["proceeds"] += r["proceeds"]
        c["cost"] += r["cost"]
        c["sells"].append(r)
        c["cost_unknown"] |= r.get("cost_unknown", False)
    for t in txs:
        if t.type in (TxType.DIVIDEND, TxType.WITHHOLDING_TAX) and t.instrument_id in cycles:
            c = find(t.instrument_id, t.date, allow_after_end=60)  # dywidenda bywa wypłacana po sprzedaży
            if c is not None:
                c["dividends"] += t.amount * fx.rate(t.currency, ccy, t.date)

    rows = []
    for iid, c_list in cycles.items():
        inst = insts[iid]
        for c in c_list:
            if not c["sells"]:
                continue  # np. pozycja przeniesiona zmianą tickera – bez sprzedaży
            result = c["proceeds"] - c["cost"]
            end = c["end"]
            rows.append({
                "instrument_id": iid, "symbol": inst.symbol, "name": inst.name, "asset_type": inst.asset_type,
                "start": c["start"].isoformat(), "end": end.isoformat() if end else None, "open": end is None,
                "days": ((end or date.today()) - c["start"]).days,
                "bought": c["bought"], "sold": c["sold"], "proceeds": c["proceeds"], "cost": c["cost"],
                "result": result, "result_pct": result / c["cost"] if c["cost"] > 1e-9 else None,
                "dividends": c["dividends"], "result_with_dividends": result + c["dividends"],
                "cost_unknown": c["cost_unknown"],
                "sells": sorted(c["sells"], key=lambda r: r["date"]),
            })
    rows.sort(key=lambda r: r["end"] or "9999", reverse=True)
    return rows


def cfd_trades(txs: list[Tx], insts: dict[int, Inst], fx: FxCache, ccy: str) -> list[dict]:
    """Zamknięte CFD: wynik i swapy zgrupowane per instrument i dzień zamknięcia."""
    grouped: dict[tuple, dict] = {}
    for t in txs:
        if t.type not in (TxType.CFD_RESULT, TxType.CFD_SWAP) or t.instrument_id is None:
            continue
        g = grouped.setdefault((t.instrument_id, t.date), {"result": 0.0, "swap": 0.0, "count": 0})
        v = t.amount * fx.rate(t.currency, ccy, t.date)
        if t.type == TxType.CFD_RESULT:
            g["result"] += v
            g["count"] += 1
        else:
            g["swap"] += v
    return sorted(
        [{"instrument_id": iid, "symbol": insts[iid].symbol, "name": insts[iid].name, "date": d.isoformat(),
          "positions": g["count"], "result": g["result"], "swap": g["swap"], "total": g["result"] + g["swap"]}
         for (iid, d), g in grouped.items()],
        key=lambda r: r["date"], reverse=True)



def _irr_newton(t: np.ndarray, a: np.ndarray, g0: float) -> float | None:
    """Szybkie IRR (ciągła stopa dzienna) metodą Newtona startującą z poprzedniego rozwiązania."""
    g = g0
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        for _ in range(30):
            e = np.exp(-g * t)
            f = float(np.sum(a * e))
            fp = float(np.sum(-t * a * e))
            if not np.isfinite(f) or not np.isfinite(fp) or fp == 0:
                return None
            step = f / fp
            g -= step
            if abs(step) < 1e-12:
                return g if np.isfinite(g) else None
    return None


def return_series(value: pd.Series, flows: pd.Series, start: date, end: date) -> pd.DataFrame:
    """Skumulowane stopy od `start` do każdego dnia okna: twr, simple (wariant „a”) i mwr (XIRR).

    MWR liczony dla każdego dnia; Newton startuje z wyniku poprzedniego dnia (zwykle 2–4 kroki), a gdy nie zbiega –
    pełne rozwiązanie z irr_daily. Ostatni punkt jest identyczny z period_result.
    """
    s_ts, e_ts = pd.Timestamp(start), pd.Timestamp(end)
    win = value.index[(value.index > s_ts) & (value.index <= e_ts)]
    out = pd.DataFrame(index=win, columns=["twr", "simple", "mwr"], dtype=float)
    if not len(win):
        return out
    v0 = float(value.loc[s_ts]) if s_ts in value.index else 0.0
    f = flows.reindex(win).fillna(0.0)
    r = twr_daily(value, flows).reindex(win).fillna(0.0)
    out["twr"] = (1 + r).cumprod() - 1
    base = v0 + f.cumsum()
    out["simple"] = ((value.reindex(win) - base) / base).where(base > 1e-6)

    flow_days = [(ts.date(), -a) for ts, a in f.items() if abs(a) > 1e-9]
    vals = value.reindex(win)
    mwr = np.full(len(win), np.nan)
    g_prev: float | None = None
    for k, ts in enumerate(win):
        d = ts.date()
        cfs = [(s_ts.date(), -v0)] + [(fd, a) for fd, a in flow_days if fd <= d] + [(d, float(vals.iloc[k]))]
        cfs = [(x, y) for x, y in cfs if abs(y) > 1e-9]
        if len(cfs) < 2 or all(y >= 0 for _, y in cfs) or all(y <= 0 for _, y in cfs):
            continue
        first = min(x for x, _ in cfs)
        t = np.array([(x - first).days for x, _ in cfs], dtype=float)
        a = np.array([y for _, y in cfs], dtype=float)
        g = _irr_newton(t, a, g_prev) if g_prev is not None else None
        if g is None:
            res = irr_daily(cfs)
            g = res[0] if res else None
        if g is None:
            continue
        g_prev = g
        mwr[k] = float(np.expm1(g * (d - first).days))
    out["mwr"] = mwr
    return out
