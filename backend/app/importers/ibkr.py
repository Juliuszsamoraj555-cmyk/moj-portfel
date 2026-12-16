"""Import Activity Statement z Interactive Brokers (CSV).

Plik składa się z sekcji: `Sekcja,Header,...` definiuje kolumny, `Sekcja,Data,...` to dane.
UWAGA: format zweryfikować na przykładowym pliku (docs/requirements.md, sekcja 8).
"""
from __future__ import annotations

import csv
import io
import re
from collections import defaultdict

from ..models import AssetType, TxType
from .base import AccountRef, ParsedOp, ParseResult, Snapshot, to_datetime, to_float

STOCK_CATEGORIES = {"stocks", "akcje", "etfs", "warrants"}
IGNORED_SECTIONS = {
    "Statement", "Account Information", "Net Asset Value", "Change in NAV", "Mark-to-Market Performance Summary",
    "Realized & Unrealized Performance Summary", "Month & Year to Date Performance Summary", "Cash Report",
    "Open Positions", "Financial Instrument Information", "Codes", "Notes/Legal Notes", "Base Currency Exchange Rate",
    "Forex Balances", "Change in Dividend Accruals", "Open Dividend Accruals", "Interest Accruals",
    "Change in Position Value", "Location of Customer Assets, Positions and Money", "Trade Date/Settle Date Cash",
    "Net Stock Position Summary", "Commission Details", "Trades Summary", "Deposits & Withdrawals Summary",
    "Dividends Summary", "Broker Interest Paid", "Broker Interest Received", "Disclosures", "Time Weighted Rate of Return",
    # Transaction Fees: opłaty transakcyjne (np. tajwański podatek od sprzedaży) są JUŻ zawarte w Comm/Fee transakcji –
    # sekcja jest informacyjna, jej dodanie liczyłoby opłatę podwójnie (zweryfikowane uzgodnieniem gotówki TWD).
    "Transaction Fees",
}
DESC_SYMBOL = re.compile(r"^\s*([A-Za-z0-9 .\-/]+?)\s*\(([A-Z]{2}[A-Z0-9]{9}\d)\)")
CA_TARGET = re.compile(r"\(([^(),]+),\s*[^()]*,\s*([A-Z]{2}[A-Z0-9]{9}\d)\)\s*$")


def _sections(content: str) -> dict[str, list[dict]]:
    """Zwraca {sekcja: [wiersze jako słowniki]} z zachowaniem nagłówka obowiązującego dla danego wiersza."""
    out: dict[str, list[dict]] = defaultdict(list)
    headers: dict[str, list[str]] = {}
    for n, row in enumerate(csv.reader(io.StringIO(content)), start=1):
        if len(row) < 2:
            continue
        sec, kind = row[0].strip().lstrip("﻿"), row[1].strip()
        if kind == "Header":
            headers[sec] = [c.strip() for c in row[2:]]
        elif kind == "Data" and sec in headers:
            d = dict(zip(headers[sec], [c.strip() for c in row[2:]]))
            d["__row"] = f"{sec}!{n}"
            out[sec].append(d)
    return out


def _desc_symbol(desc: str) -> tuple[str | None, str | None]:
    m = DESC_SYMBOL.match(desc or "")
    return (m.group(1).strip(), m.group(2)) if m else (None, None)


def parse(content_bytes: bytes, filename: str) -> ParseResult:
    res = ParseResult(broker="IBKR")
    try:
        content = content_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = content_bytes.decode("latin-1")
    secs = _sections(content)
    if not secs:
        res.error("plik", "To nie wygląda na Activity Statement IBKR (CSV)")
        return res

    info = {r.get("Field Name"): r.get("Field Value") for r in secs.get("Account Information", [])}
    number = (info.get("Account") or "").split()[0] if info.get("Account") else ""
    base = (info.get("Base Currency") or "").upper()
    if not number:
        m = re.search(r"(U\d{5,})", filename)
        number = m.group(1) if m else ""
    if not number or len(base) != 3:
        res.error("Account Information", "Brak numeru konta lub waluty bazowej w pliku")
    acc = AccountRef("IBKR", number or "IBKR", base or "USD", name=f"IBKR {number}")
    res.accounts[acc.key] = acc
    snap = Snapshot()
    res.snapshots[acc.key] = snap

    for sec in secs:
        if sec not in IGNORED_SECTIONS and sec not in HANDLERS:
            res.warnings.append(f"Nieobsługiwana sekcja '{sec}' ({len(secs[sec])} wierszy) – sprawdź uzgodnienie salda")

    # metadane instrumentów
    for r in secs.get("Financial Instrument Information", []):
        sym = r.get("Symbol", "").split(",")[0].strip()
        if not sym:
            continue
        typ = (r.get("Type") or "").upper()
        res.instruments[sym] = {
            "isin": r.get("Security ID") or None,
            "name": r.get("Description"),
            "exchange": r.get("Listing Exch"),
            "asset_type": AssetType.ETF if typ == "ETF" else (AssetType.ETN if typ == "ETN" else AssetType.STOCK),
            "multiplier": to_float(r.get("Multiplier")) or 1.0,
        }

    # transakcje: gdy plik ma wiersze "Order" – bierzemy tylko je (wykonania cząstkowe są ich rozbiciem)
    trades = [r for r in secs.get("Trades", []) if r.get("DataDiscriminator", "Order") in ("Order", "Trade", "Execution")]
    if any(r.get("DataDiscriminator", "Order") == "Order" for r in trades):
        trades = [r for r in trades if r.get("DataDiscriminator", "Order") == "Order"]
    secs["Trades"] = trades

    for sec, handler in HANDLERS.items():
        for r in secs.get(sec, []):
            try:
                handler(res, acc, r)
            except Exception as exc:  # noqa: BLE001
                res.error(r.get("__row", sec), f"Błąd przetwarzania: {exc}")

    _group_corporate_actions(res)

    # uzgodnienie: otwarte pozycje i gotówka na koniec okresu
    for r in secs.get("Open Positions", []):
        if r.get("DataDiscriminator", "Summary") != "Summary":
            continue
        if (r.get("Asset Category") or "").lower() not in STOCK_CATEGORIES:
            continue
        q = to_float(r.get("Quantity"))
        sym = r.get("Symbol")
        if q is not None:
            snap.positions[sym] = snap.positions.get(sym, 0.0) + q
        px, val = to_float(r.get("Close Price")), to_float(r.get("Value"))
        if px is not None:
            snap.prices[sym] = px
        if val is not None:
            snap.values[sym] = snap.values.get(sym, 0.0) + val
            snap.value_currency[sym] = r.get("Currency") or acc.currency
    for r in secs.get("Net Asset Value", []):
        if (r.get("Asset Class") or "").strip() == "Total":
            snap.total_value = to_float(r.get("Current Total"))
    for r in secs.get("Cash Report", []):
        field = r.get("Currency Summary") or ""
        ccy = r.get("Currency") or ""
        if field == "Ending Cash" and len(ccy) == 3:
            v = to_float(r.get("Total"))
            if v is not None:
                snap.cash[ccy] = v

    period = next((r.get("Field Value") for r in secs.get("Statement", []) if r.get("Field Name") == "Period"), None)
    if period and " - " in period:
        a, b = period.split(" - ", 1)
        from datetime import datetime as _dt

        for fmt in ("%B %d, %Y", "%Y-%m-%d"):
            try:
                res.period = (_dt.strptime(a.strip(), fmt).date(), _dt.strptime(b.strip(), fmt).date())
                break
            except ValueError:
                continue
    if res.period == (None, None):
        dates = [o.date for o in res.ops]
        res.period = (min(dates, default=None), max(dates, default=None))
    snap.as_of = res.period[1]
    return res


# ---------------------------------------------------------------- sekcje

def _trades(res: ParseResult, acc: AccountRef, r: dict):
    cat = (r.get("Asset Category") or "").lower()
    ccy = r.get("Currency")
    sym = r.get("Symbol")
    dt = to_datetime(r.get("Date/Time"))
    qty = to_float(r.get("Quantity"))
    proceeds = to_float(r.get("Proceeds")) or 0.0
    comm_key = next((k for k in r if k.startswith("Comm")), None)
    comm = to_float(r.get(comm_key)) if comm_key else 0.0
    comm = comm or 0.0
    ref = r["__row"]
    if dt is None or qty is None:
        res.error(ref, f"Nieczytelna data/ilość transakcji: {sym}")
        return

    if cat in STOCK_CATEGORIES:
        typ = TxType.BUY if qty > 0 else TxType.SELL
        meta = res.instruments.setdefault(sym, {"asset_type": AssetType.STOCK})
        meta.setdefault("currency", ccy)
        meta["currency"] = ccy
        res.ops.append(ParsedOp(
            account_key=acc.key, type=typ, date=dt.date(), time=dt, amount=proceeds + comm, currency=ccy,
            symbol=sym, quantity=abs(qty), price=to_float(r.get("T. Price")), commission=comm,
            instrument_currency=ccy, row=ref, description=f"{typ} {abs(qty):g} {sym} @ {r.get('T. Price')}",
        ))
    elif cat == "forex":
        if "." not in (sym or ""):
            res.error(ref, f"Nieznany format pary walutowej: {sym}")
            return
        base_c, quote_c = sym.split(".", 1)
        gid = f"IBKR:{acc.number}:FX:{dt.isoformat()}:{sym}:{qty}"
        res.ops.append(ParsedOp(acc.key, TxType.FX, dt.date(), qty, base_c, time=dt, group_id=gid, row=ref,
                                description=f"Przewalutowanie {sym} {qty:g}"))
        res.ops.append(ParsedOp(acc.key, TxType.FX, dt.date(), proceeds, quote_c, time=dt, group_id=gid, row=ref,
                                description=f"Przewalutowanie {sym} {qty:g}"))
        if comm:
            res.ops.append(ParsedOp(acc.key, TxType.FEE, dt.date(), comm, acc.currency, time=dt, group_id=gid, row=ref,
                                    description=f"Prowizja za przewalutowanie {sym}"))
    else:
        res.error(ref, f"Kategoria '{r.get('Asset Category')}' ({sym}) nie jest obsługiwana w MVP")


def _cash_simple(typ_pos: str, typ_neg: str | None = None, date_key: str = "Date"):
    def handler(res: ParseResult, acc: AccountRef, r: dict):
        ccy = r.get("Currency") or ""
        if ccy.lower().startswith("total") or len(ccy) != 3:
            return
        amt = to_float(r.get("Amount"))
        dt = to_datetime(r.get(date_key) or r.get("Date") or r.get("Date/Time") or r.get("Settle Date"))
        if amt is None or dt is None:
            res.error(r["__row"], f"Nieczytelna kwota/data: {r}")
            return
        desc = r.get("Description") or ""
        typ = typ_pos if (amt >= 0 or typ_neg is None) else typ_neg
        if typ in (TxType.DEPOSIT, TxType.WITHDRAWAL) and re.search(r"transfer (to|from)|internal", desc, re.I):
            typ = TxType.TRANSFER
        sym, isin = _desc_symbol(desc)
        if not sym and r.get("Symbol"):
            sym = r.get("Symbol")
        if typ == TxType.DIVIDEND and "return of capital" in desc.lower():
            res.warnings.append(f"{r['__row']}: zwrot kapitału ({amt} {ccy}, {sym}) ujęty jako dywidenda – podatkowo obniża koszt nabycia")
        res.ops.append(ParsedOp(acc.key, typ, dt.date(), amt, ccy, time=dt, symbol=sym, isin=isin, description=desc,
                                row=r["__row"]))
        if sym:
            res.instruments.setdefault(sym, {"asset_type": AssetType.STOCK, "isin": isin})
    return handler


def _corporate_actions(res: ParseResult, acc: AccountRef, r: dict):
    cat = (r.get("Asset Category") or "").lower()
    if cat.startswith("total") or not cat:
        return
    desc = r.get("Description") or ""
    dt = to_datetime(r.get("Date/Time") or r.get("Report Date"))
    qty = to_float(r.get("Quantity")) or 0.0
    proceeds = to_float(r.get("Proceeds")) or 0.0
    ccy = r.get("Currency")
    m = CA_TARGET.search(desc)
    sym, isin = (m.group(1).strip(), m.group(2)) if m else _desc_symbol(desc)
    if dt is None or not sym:
        res.error(r["__row"], f"Nie rozpoznano zdarzenia korporacyjnego: {desc}")
        return
    src_sym, _ = _desc_symbol(desc)
    res.instruments.setdefault(sym, {"asset_type": AssetType.STOCK, "isin": isin, "currency": ccy})
    op = ParsedOp(acc.key, TxType.CORPORATE_ACTION, dt.date(), proceeds, ccy, time=dt, symbol=sym, isin=isin,
                  quantity=qty, description=desc, row=r["__row"],
                  group_id=f"IBKR:{acc.number}:CA:{dt.date()}:{src_sym or sym}")
    if proceeds and qty < 0:
        op.type = TxType.SELL  # wypłata gotówkowa za papiery (np. przejęcie za gotówkę)
        op.quantity = abs(qty)
        op.group_id = None
        res.warnings.append(f"{r['__row']}: zdarzenie z wypłatą gotówki potraktowane jako sprzedaż: {desc}")
    elif proceeds:
        res.warnings.append(f"{r['__row']}: zdarzenie korporacyjne z gotówką {proceeds} {ccy} – sprawdź: {desc}")
    res.ops.append(op)


def _group_corporate_actions(res: ParseResult):
    groups = defaultdict(list)
    for o in res.ops:
        if o.type == TxType.CORPORATE_ACTION:
            groups[o.group_id].append(o)
    for gid, items in groups.items():
        if len({o.symbol for o in items}) > 1 and not any((o.quantity or 0) < 0 for o in items):
            res.warnings.append(f"Zdarzenie {gid}: przyznano nowe papiery bez zabrania starych (spin-off?) – koszt 0, sprawdź")


def _transfers(res: ParseResult, acc: AccountRef, r: dict):
    cat = (r.get("Asset Category") or "").lower()
    if cat.startswith("total") or not cat:
        return
    dt = to_datetime(r.get("Date"))
    direction = (r.get("Direction") or "").lower()
    sym = r.get("Symbol")
    ccy = r.get("Currency")
    if dt is None:
        res.error(r["__row"], f"Nieczytelna data transferu: {r}")
        return
    if cat in STOCK_CATEGORIES:
        qty = abs(to_float(r.get("Qty")) or 0.0)
        typ = TxType.SECURITY_IN if direction.startswith("in") else TxType.SECURITY_OUT
        res.instruments.setdefault(sym, {"asset_type": AssetType.STOCK, "currency": ccy})
        res.ops.append(ParsedOp(acc.key, typ, dt.date(), 0.0, ccy, time=dt, symbol=sym, quantity=qty,
                                price=to_float(r.get("Xfer Price")), description=f"Transfer {direction} {qty:g} {sym}",
                                row=r["__row"]))
        if typ == TxType.SECURITY_IN:
            res.warnings.append(f"{r['__row']}: transfer papierów {sym} – uzupełnij koszt nabycia w operacji (brak w raporcie)")
    elif cat == "cash":
        amt = to_float(r.get("Cash Amount")) or to_float(r.get("Market Value")) or 0.0
        res.ops.append(ParsedOp(acc.key, TxType.TRANSFER, dt.date(), amt, ccy, time=dt, row=r["__row"],
                                description=f"Transfer gotówki {direction}"))
    else:
        res.error(r["__row"], f"Transfer kategorii '{cat}' nieobsługiwany")


HANDLERS = {
    "Trades": _trades,
    "Deposits & Withdrawals": _cash_simple(TxType.DEPOSIT, TxType.WITHDRAWAL, "Settle Date"),
    "Dividends": _cash_simple(TxType.DIVIDEND),
    "Payment In Lieu Of Dividends": _cash_simple(TxType.DIVIDEND),
    "Withholding Tax": _cash_simple(TxType.WITHHOLDING_TAX),
    "Interest": _cash_simple(TxType.INTEREST),
    "Fees": _cash_simple(TxType.FEE),
    "Other Fees": _cash_simple(TxType.FEE),
    "Corporate Actions": _corporate_actions,
    "Transfers": _transfers,
}
