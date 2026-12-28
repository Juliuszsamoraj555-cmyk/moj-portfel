"""Podatek od zysków kapitałowych („podatek Belki”, PIT-38) – szacunek na podstawie zaimportowanych operacji.

Zasady (do weryfikacji z broszurą PIT-38 i doradcą – kalkulator nie jest poradą podatkową):
  * stawka 19%; dochód = przychód ze zbycia − koszty (cena zakupu z prowizją, prowizja od sprzedaży);
  * koszt nabycia metodą FIFO osobno dla każdego konta (art. 24 ust. 10 ustawy o PIT);
  * waluty: średni kurs NBP z ostatniego dnia roboczego przed dniem transakcji (art. 11a) – osobno dla zakupu
    i dla sprzedaży; operacje rozliczone w PLN (np. konto PLN w XTB kupujące akcje z USA) – po faktycznej kwocie PLN;
  * CFD (instrumenty pochodne): zrealizowany wynik i punkty swapowe w roku – dodatnie to przychód, ujemne koszt;
  * zyski i straty ze wszystkich kont (i CFD) w roku się kompensują; strata z 5 poprzednich lat obniża dochód;
  * dywidendy zagraniczne: 19% od kwoty brutto minus podatek pobrany za granicą, nie więcej niż stawka z umowy
    o unikaniu podwójnego opodatkowania (UPO) ani niż 19%;
  * pomijane (rozlicza płatnik): dywidendy ze spółek notowanych na GPW, odsetki od wolnych środków w XTB;
  * konta IKE / IKZE są pomijane.
"""
from __future__ import annotations

import bisect
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Account, AssetType, Instrument, TxType
from . import engine as E
from . import nbp

RATE = 0.19

# Stawki podatku od dywidend z UPO (inwestor portfelowy). Domyślnie 19% – sprawdź umowę dla danego kraju.
TREATY_DIVIDEND = {
    "US": 0.15, "TW": 0.10, "CN": 0.10, "HK": 0.10, "JP": 0.10, "DE": 0.15, "NL": 0.15, "FR": 0.15, "GB": 0.10,
    "IE": 0.15, "SE": 0.15, "CH": 0.15, "IT": 0.10, "ES": 0.15, "CA": 0.15, "DK": 0.15, "NO": 0.15, "FI": 0.15,
    "AT": 0.15, "BE": 0.15, "LU": 0.15,
}
SUFFIX_COUNTRY = {
    "": "US", "DE": "DE", "F": "DE", "AS": "NL", "L": "GB", "PA": "FR", "TW": "TW", "TWO": "TW", "HK": "HK",
    "SS": "CN", "SZ": "CN", "ST": "SE", "WA": "PL", "SW": "CH", "MI": "IT", "MC": "ES", "T": "JP", "TO": "CA",
    "CO": "DK", "OL": "NO", "HE": "FI", "VI": "AT", "BR": "BE", "IR": "IE",
}


def round_pln(v: float) -> int:
    """Art. 63 Ordynacji: końcówki poniżej 50 gr pomija się, 50 gr i więcej podwyższa do pełnego złotego."""
    return int(math.floor(abs(v) + 0.5)) * (1 if v >= 0 else -1)


def country_of(inst: Instrument | None) -> str | None:
    if inst is None:
        return None
    if inst.isin and len(inst.isin) >= 2 and inst.isin[:2].isalpha():
        return inst.isin[:2].upper()
    ys = (inst.yahoo_symbol or "").upper()
    suf = ys.rsplit(".", 1)[1] if "." in ys and not ys.startswith("^") else ""
    return SUFFIX_COUNTRY.get(suf)


class Rates:
    """Kurs waluty → PLN z dnia roboczego poprzedzającego dany dzień: NBP, a gdy brak – kurs rynkowy (oznaczany)."""

    def __init__(self, nbp_rates: dict[str, list[tuple[date, float]]], fallback=None):
        self.nbp = {c: ([d for d, _ in v], [x for _, x in v]) for c, v in nbp_rates.items()}
        self.fallback = fallback
        self.approx: set[str] = set()

    def before(self, ccy: str, d: date) -> tuple[float, date | None, str]:
        if ccy == "PLN":
            return 1.0, None, "PLN"
        if ccy in self.nbp:
            dates, vals = self.nbp[ccy]
            i = bisect.bisect_left(dates, d) - 1  # ostatnie notowanie ściśle przed dniem d
            if i >= 0 and (d - dates[i]).days <= 14:
                return vals[i], dates[i], "NBP"
        self.approx.add(ccy)
        return self.fallback(ccy, d), None, "rynkowy"


@dataclass
class YearResult:
    year: int
    przychod: float = 0.0
    koszty: float = 0.0

    @property
    def dochod(self) -> float:
        return self.przychod - self.koszty


def _ledger_inputs(db: Session):
    accounts = {a.id: a for a in db.scalars(select(Account))}
    taxable = {a.id for a in accounts.values() if (a.account_type or "STANDARD") == "STANDARD"}
    instruments = {i.id: i for i in db.scalars(select(Instrument))}
    from .portfolio import Ctx

    ctx = Ctx(db, "PLN", sorted(taxable) or None)
    txs = [t for t in ctx.txs() if t.account_id in taxable]
    return accounts, taxable, instruments, ctx, txs


def compute(db: Session, year: int, use_losses: bool = True, fetch_rates: bool = True) -> dict:
    accounts, taxable, instruments, ctx, txs = _ledger_inputs(db)
    excluded = [a.name for a in accounts.values() if a.id not in taxable]
    if not txs:
        return {"year": year, "empty": True, "excluded_accounts": excluded}

    # kursy NBP dla wszystkich walut rozliczeń
    currencies = {t.currency for t in txs}
    first = min(t.date for t in txs)
    nbp_errors = nbp.ensure(db, currencies, first, date(year, 12, 31)) if fetch_rates else {}
    md = ctx.md

    def market_fallback(ccy: str, d: date) -> float:
        s = md.fx_series(ccy, "PLN")
        if s is None or s.empty:
            raise E.MissingDataError(f"Brak kursu {ccy}/PLN (NBP i rynkowego)")
        s = s.sort_index()
        prior = s[s.index < pd.Timestamp(d)]
        return float((prior if len(prior) else s).iloc[-1])

    rates = Rates(nbp.load(db, currencies), market_fallback)
    ledger = E.run_ledger(txs, ctx.insts)

    # --- wszystkie lata (do rozliczenia strat) – sprzedaże i CFD
    years: dict[int, YearResult] = {}
    sales_rows, cfd_rows = [], []
    per_broker = defaultdict(lambda: {"przychod": 0.0, "koszty": 0.0})
    for r in ledger.realized:
        y = r.date.year
        if y > year:
            continue
        rate_s, rate_s_date, src_s = rates.before(r.proceeds_ccy, r.date)
        przychod = r.proceeds * rate_s
        koszt = 0.0
        buy_info = []
        for lot in r.lots:
            rate_b, rate_b_date, src_b = rates.before(lot.cost_ccy, lot.date)
            koszt += lot.cost * rate_b
            buy_info.append({"date": lot.date.isoformat(), "quantity": lot.quantity, "cost": lot.cost, "ccy": lot.cost_ccy,
                             "rate": rate_b, "rate_date": rate_b_date.isoformat() if rate_b_date else None})
        yr = years.setdefault(y, YearResult(y))
        yr.przychod += przychod
        yr.koszty += koszt
        if y == year:
            acc = accounts[r.account_id]
            inst = instruments.get(r.instrument_id)
            per_broker[acc.broker]["przychod"] += przychod
            per_broker[acc.broker]["koszty"] += koszt
            sales_rows.append({
                "date": r.date.isoformat(), "account": acc.name, "broker": acc.broker,
                "symbol": inst.symbol if inst else str(r.instrument_id), "name": inst.name if inst else None,
                "quantity": r.quantity, "proceeds": r.proceeds, "proceeds_ccy": r.proceeds_ccy,
                "rate": rate_s, "rate_date": rate_s_date.isoformat() if rate_s_date else None, "rate_source": src_s,
                "przychod": przychod, "koszty": koszt, "dochod": przychod - koszt,
                "cost_unknown": any(not lot.cost_known for lot in r.lots), "buys": buy_info,
            })
    for t in txs:
        if t.type not in (TxType.CFD_RESULT, TxType.CFD_SWAP) or t.date.year > year:
            continue
        rate, rate_date, src = rates.before(t.currency, t.date)
        v = t.amount * rate
        yr = years.setdefault(t.date.year, YearResult(t.date.year))
        if v >= 0:
            yr.przychod += v
        else:
            yr.koszty += -v
        if t.date.year == year:
            acc = accounts[t.account_id]
            per_broker[acc.broker]["przychod" if v >= 0 else "koszty"] += abs(v)
            inst = instruments.get(t.instrument_id)
            cfd_rows.append({"date": t.date.isoformat(), "account": acc.name, "symbol": inst.symbol if inst else None,
                             "type": "wynik" if t.type == TxType.CFD_RESULT else "swap", "amount": t.amount,
                             "ccy": t.currency, "rate": rate, "pln": v})

    # --- straty z lat ubiegłych (automatycznie: najstarsze najpierw, do wysokości dochodu, max 5 lat)
    remaining: dict[int, float] = {}
    loss_log = []
    deducted_now = 0.0
    for y in sorted(set(years) | {year}):
        if y > year:
            break
        yr = years.get(y, YearResult(y))
        income = yr.dochod
        used_this_year = 0.0
        if use_losses and income > 0:
            for ly in sorted(remaining):
                if ly < y - 5 or remaining[ly] <= 0:
                    continue
                take = min(remaining[ly], income - used_this_year)
                if take <= 0:
                    break
                remaining[ly] -= take
                used_this_year += take
                if y == year:
                    loss_log.append({"from_year": ly, "deducted": take})
        if y == year:
            deducted_now = used_this_year
        if income < 0:
            remaining[y] = -income
    available_losses = [{"year": ly, "loss": -years[ly].dochod, "remaining": remaining.get(ly, 0.0)}
                        for ly in sorted(remaining) if ly < year and ly >= year - 5]

    cur = years.get(year, YearResult(year))
    dochod = cur.dochod
    podstawa = round_pln(max(dochod - deducted_now, 0.0))
    podatek_c = round_pln(podstawa * RATE)

    # --- dywidendy zagraniczne (sekcja G) i odsetki od zagranicznych brokerów
    div_groups: dict[tuple, dict] = {}
    skipped = {"gpw_dividends": 0.0, "xtb_interest": 0.0}
    for t in txs:
        if t.date.year != year:
            continue
        acc = accounts[t.account_id]
        if t.type in (TxType.INTEREST, TxType.INTEREST_TAX):
            if acc.broker == "XTB":
                if t.type == TxType.INTEREST:
                    skipped["xtb_interest"] += t.amount * rates.before(t.currency, t.date)[0]
                continue
            key = ("interest", t.date, acc.id, None)
        elif t.type in (TxType.DIVIDEND, TxType.WITHHOLDING_TAX) and t.instrument_id:
            inst = instruments.get(t.instrument_id)
            if inst and (inst.yahoo_symbol or "").upper().endswith(".WA"):
                if t.type == TxType.DIVIDEND:
                    skipped["gpw_dividends"] += t.amount * rates.before(t.currency, t.date)[0]
                continue
            key = ("dividend", t.date, acc.id, t.instrument_id)
        else:
            continue
        g = div_groups.setdefault(key, {"gross": 0.0, "wht": 0.0, "ccy": t.currency, "date": t.date, "acc": acc,
                                        "inst": instruments.get(t.instrument_id) if t.instrument_id else None,
                                        "kind": key[0]})
        if t.type in (TxType.DIVIDEND, TxType.INTEREST):
            g["gross"] += t.amount
        else:
            g["wht"] += -t.amount  # podatek pobrany (dodatni); korekty/zwroty go zmniejszają
    # korekty / storna (ujemna kwota brutto w innym dniu) znoszą się z wypłatą, której dotyczą:
    # najpierw ta sama kwota, w przeciwnym razie ostatnia wcześniejsza wypłata tego samego papieru
    ordered = sorted(div_groups.values(), key=lambda g: g["date"])
    for g in ordered:
        if g["gross"] >= -1e-9:
            continue
        same = [h for h in ordered if h is not g and h["acc"] is g["acc"] and h["inst"] is g["inst"]
                and h["gross"] > 0 and h["date"] <= g["date"]]
        target = next((h for h in reversed(same) if abs(h["gross"] + g["gross"]) < 0.005), same[-1] if same else None)
        if target is not None:
            target["gross"] += g["gross"]
            target["wht"] += g["wht"]
            g["gross"] = g["wht"] = 0.0
    div_rows = []
    for g in ordered:
        if abs(g["gross"]) < 1e-9 and abs(g["wht"]) < 1e-9:
            continue
        rate, rate_date, src = rates.before(g["ccy"], g["date"])
        gross = g["gross"] * rate
        wht = max(g["wht"], 0.0) * rate
        country = country_of(g["inst"]) if g["kind"] == "dividend" else None
        limit = TREATY_DIVIDEND.get(country, RATE) if g["kind"] == "dividend" else RATE
        tax_pl = RATE * max(gross, 0.0)
        credit = min(wht, limit * max(gross, 0.0), tax_pl)
        div_rows.append({
            "date": g["date"].isoformat(), "kind": g["kind"], "account": g["acc"].name,
            "symbol": g["inst"].symbol if g["inst"] else None, "name": g["inst"].name if g["inst"] else None,
            "country": country, "ccy": g["ccy"], "gross_orig": g["gross"], "wht_orig": g["wht"],
            "rate": rate, "rate_date": rate_date.isoformat() if rate_date else None, "rate_source": src,
            "gross": gross, "wht": wht, "wht_pct": (wht / gross) if gross > 0 else None, "limit": limit,
            "tax_pl": tax_pl, "credit": credit, "to_pay": tax_pl - credit,
            "excess_wht": max(wht - limit * max(gross, 0.0), 0.0),
        })
    g_tax = sum(r["tax_pl"] for r in div_rows)
    g_credit = sum(r["credit"] for r in div_rows)
    g_to_pay = round_pln(max(g_tax - g_credit, 0.0))

    overview = []
    for y in sorted(years):
        if y > year:
            continue
        yr = years[y]
        overview.append({"year": y, "przychod": yr.przychod, "koszty": yr.koszty, "dochod": yr.dochod})

    notes = [
        "Szacunek na podstawie zaimportowanych operacji – nie zastępuje PIT-8C od brokera ani porady doradcy podatkowego.",
        "Kurs NBP z ostatniego dnia roboczego przed dniem transakcji (art. 11a ustawy o PIT). Część źródeł wskazuje dzień "
        "rozliczenia transakcji – w razie wątpliwości warto to potwierdzić.",
        "Koszt nabycia metodą FIFO osobno dla każdego konta; operacje rozliczone w PLN liczone po faktycznej kwocie w PLN.",
        "Straty z lat ubiegłych odliczane automatycznie (od najstarszej, do wysokości dochodu – wariant jednorazowy do 5 mln zł). "
        "Jeśli w poprzednich zeznaniach rozliczałeś je inaczej, wynik trzeba skorygować.",
        "Pominięto (rozlicza płatnik): dywidendy ze spółek z GPW i odsetki od wolnych środków w XTB.",
        "Nieuwzględnione: różnice kursowe na samej gotówce w walutach obcych.",
    ]
    if any(r["excess_wht"] > 0.005 for r in div_rows):
        notes.append("Przy części dywidend podatek pobrany za granicą przekracza stawkę z umowy (UPO) – nadwyżki nie można "
                     "odliczyć w Polsce; można ją odzyskać tylko w kraju źródła.")
    if rates.approx:
        notes.append(f"Brak kursów NBP dla: {', '.join(sorted(rates.approx))} – użyto kursów rynkowych (wynik przybliżony).")

    return {
        "year": year, "deadline": f"{year + 1}-04-30", "excluded_accounts": excluded,
        "available_years": sorted({t.date.year for t in txs} | {date.today().year}),
        "fx_source": "NBP" if not rates.approx else "NBP + rynkowe (przybliżone)", "nbp_errors": nbp_errors,
        "section_c": {"przychod": cur.przychod, "koszty": cur.koszty, "dochod": max(dochod, 0.0), "strata": max(-dochod, 0.0)},
        "losses": {"use": use_losses, "deducted": deducted_now, "from": loss_log, "available": available_losses},
        "section_d": {"podstawa": podstawa, "podatek": podatek_c},
        "section_g": {"tax_pl": g_tax, "credit": g_credit, "to_pay": g_to_pay},
        "total_to_pay": podatek_c + g_to_pay,
        "per_broker": {b: {**v, "dochod": v["przychod"] - v["koszty"]} for b, v in per_broker.items()},
        "sales": sorted(sales_rows, key=lambda r: r["date"]),
        "cfd": cfd_rows,
        "dividends": div_rows,
        "skipped": skipped,
        "years": overview,
        "notes": notes,
    }
