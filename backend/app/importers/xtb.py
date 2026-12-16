"""Import eksportu historii konta XTB (xStation 5, plik .xlsx – po jednym na konto walutowe).

Format (zweryfikowany na prawdziwym eksporcie z 12.2026):
  * arkusze „Cash Operations”, „Open Positions”, „Closed Positions”;
  * nagłówek arkusza: „Account number | 12345678”, zakres dat; waluty konta brak – bierzemy ją z nazwy pliku
    (`PLN_12345678_…xlsx`) albo z podsumowania otwartych pozycji;
  * Cash Operations: Type | Instrument | Ticker | Category | Time (UTC) | Amount | ID | Comment | Product | Position ID,
    ostatni wiersz „Total” = suma kwot = saldo gotówki (używane do uzgodnienia);
  * komentarz transakcji: „OPEN BUY AMZN.US 0.0948 @ 263.62” albo starszy „OPEN BUY 0.6172 @ 162.48”,
    przy częściowym wykonaniu „CLOSE BUY 0.0807/1.0807 @ 222.65” (wykonano 0.0807 z 1.0807).

Gotówka i akcje/ETF: źródłem prawdy są operacje gotówkowe. CFD: wynik i swapy z operacji gotówkowych
(ujmowane w dniu zamknięcia); otwarte pozycje CFD – z arkusza otwartych pozycji.
"""
from __future__ import annotations

import re
from io import BytesIO

from openpyxl import load_workbook

from ..models import AssetType, TxType
from ..services.symbols import XTB_SUFFIX, xtb_symbol_parts
from .base import AccountRef, ParsedOp, ParseResult, Snapshot, to_datetime, to_float

CASH_TYPES = {
    # EN (xStation 5)
    "deposit": TxType.DEPOSIT,
    "withdrawal": TxType.WITHDRAWAL,
    "stock purchase": TxType.BUY,
    "stocks/etf purchase": TxType.BUY,
    "stock sell": TxType.SELL,
    "stock sale": TxType.SELL,
    "stocks/etf sale": TxType.SELL,
    "dividend": TxType.DIVIDEND,
    "divident": TxType.DIVIDEND,
    "withholding tax": TxType.WITHHOLDING_TAX,
    "free funds interest": TxType.INTEREST,
    "free-funds interest": TxType.INTEREST,
    "free funds interest tax": TxType.INTEREST_TAX,
    "free-funds interest tax": TxType.INTEREST_TAX,
    "close trade": TxType.CFD_RESULT,
    "swap": TxType.CFD_SWAP,
    "rollover": TxType.CFD_SWAP,
    "sec fee": TxType.FEE,
    "commission": TxType.FEE,
    "tax ifft": TxType.FEE,
    "transfer": TxType.TRANSFER,
    "subaccount transfer": TxType.TRANSFER,
    "correction": TxType.ADJUSTMENT,
    "adjustment": TxType.ADJUSTMENT,
    # PL
    "wpłata": TxType.DEPOSIT,
    "wypłata": TxType.WITHDRAWAL,
    "zakup akcji": TxType.BUY,
    "zakup akcji/etf": TxType.BUY,
    "sprzedaż akcji": TxType.SELL,
    "sprzedaż akcji/etf": TxType.SELL,
    "dywidenda": TxType.DIVIDEND,
    "podatek u źródła": TxType.WITHHOLDING_TAX,
    "podatek od dywidend": TxType.WITHHOLDING_TAX,
    "odsetki od wolnych środków": TxType.INTEREST,
    "podatek od odsetek od wolnych środków": TxType.INTEREST_TAX,
    "zamknięcie pozycji": TxType.CFD_RESULT,
    "punkty swapowe": TxType.CFD_SWAP,
    "opłata sec": TxType.FEE,
    "prowizja": TxType.FEE,
    "przelew": TxType.TRANSFER,
    "korekta": TxType.ADJUSTMENT,
}

CATEGORY = {"STOCK": AssetType.STOCK, "ETF": AssetType.ETF, "ETN": AssetType.ETN, "ETC": AssetType.ETC,
            "CFD": AssetType.CFD, "AKCJE": AssetType.STOCK}

COLS = {
    "type": ["type", "typ"],
    "name": ["instrument", "instrument/position", "instrument/pozycja"],
    "ticker": ["ticker", "symbol"],
    "category": ["category", "kategoria"],
    "time": ["time", "czas", "time (utc)", "czas (utc)"],
    "amount": ["amount", "kwota"],
    "id": ["id"],
    "comment": ["comment", "komentarz"],
    "position_id": ["position id", "id pozycji"],
    "volume": ["volume", "wolumen"],
    "value": ["value", "wartość"],
    "current_price": ["current price", "cena bieżąca", "aktualna cena", "bieżąca cena"],
    "open_price": ["open price", "cena otwarcia"],
    "open_time": ["open time (utc)", "open time", "czas otwarcia (utc)", "czas otwarcia"],
    "close_time": ["close time (utc)", "close time", "czas zamknięcia (utc)"],
}

TRADE_RE = re.compile(
    r"(OPEN|CLOSE)\s+(BUY|SELL)\s+(?:(?P<sym>[A-Z0-9][A-Z0-9.\-_]*)\s+)?(?P<qty>[\d.]+)(?:\s*/\s*(?P<total>[\d.]+))?"
    r"\s*@\s*(?P<price>[\d.]+)", re.I)
FILENAME_RE = re.compile(r"(?:^|[/\\_])([A-Z]{3})_(\d+)_")


def _norm(v) -> str:
    return str(v).strip().lower() if v is not None else ""


def _find_header(rows, required: list[str]) -> tuple[int, dict[str, int]] | None:
    for i, row in enumerate(rows[:40]):
        cells = [_norm(c) for c in row]
        mapping: dict[str, int] = {}
        for key, names in COLS.items():
            for j, c in enumerate(cells):
                if c in names and key not in mapping:
                    mapping[key] = j
        if all(k in mapping for k in required):
            return i, mapping
    return None


def _sheet(sheets: dict, *keywords: str):
    for title, rows in sheets.items():
        t = title.lower()
        if any(k in t for k in keywords):
            return title, rows
    return None, None


def instrument_key(ticker: str, category: str | None) -> str:
    """CFD i akcja mogą mieć ten sam ticker (np. TTWO.US) – to różne instrumenty."""
    return f"{ticker}#CFD" if (category or "").upper() == "CFD" else ticker


def parse(content: bytes, filename: str) -> ParseResult:
    res = ParseResult(broker="XTB")
    try:
        # bez read_only: eksport XTB ma błędnie zapisany wymiar arkusza i tryb read_only ucina dane
        wb = load_workbook(BytesIO(content), data_only=True)
    except Exception as exc:  # noqa: BLE001
        res.error("plik", f"Nie można odczytać pliku xlsx: {exc}")
        return res
    sheets = {ws.title: [tuple(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}

    number, currency = None, None
    for rows in sheets.values():
        for row in rows[:6]:
            if row and _norm(row[0]) in ("account number", "numer rachunku", "numer konta") and len(row) > 1:
                number = str(row[1]).strip().removesuffix(".0")
    m = FILENAME_RE.search(filename)
    if m:
        currency = m.group(1)
        number = number or m.group(2)
    _, open_rows = _sheet(sheets, "open", "otwart")
    if open_rows and not currency:
        for row in open_rows[:8]:
            if row and len(row) > 3 and _norm(row[1]) == "open position value" and row[3]:
                currency = str(row[3]).strip().upper()
    if not number:
        res.error("nagłówek", "Brak numeru rachunku w pliku")
    if not currency:
        res.error("nagłówek", "Nie ustalono waluty konta – nazwa pliku powinna zaczynać się od waluty, np. PLN_12345678_…")
    acc = AccountRef("XTB", number or "XTB", currency or "PLN", name=f"XTB {currency or ''} {number or ''}".strip())
    res.accounts[acc.key] = acc
    snap = Snapshot()
    res.snapshots[acc.key] = snap

    title, rows = _sheet(sheets, "cash", "gotówk")
    hdr = _find_header(rows, ["type", "time", "amount"]) if rows else None
    if not hdr:
        res.error("plik", "Nie znaleziono arkusza operacji gotówkowych (Cash Operations)")
    else:
        _parse_cash(res, acc, snap, title, rows, *hdr)

    if open_rows:
        otitle = _sheet(sheets, "open", "otwart")[0]
        for row in open_rows[:6]:
            if row and _norm(row[0]).startswith(("data as of", "dane na")):
                dt = to_datetime(row[1])
                if dt:
                    snap.as_of = dt.date()
        ohdr = _find_header(open_rows, ["ticker", "volume", "open_price"])
        if ohdr:
            _parse_open(res, acc, snap, otitle, open_rows, *ohdr)

    if open_rows:
        for row in open_rows[:8]:
            if row and len(row) > 2 and _norm(row[1]) == "open position value":
                ov = to_float(row[2])
                if ov is not None:
                    snap.total_value = ov + snap.cash.get(acc.currency, 0.0)
    _infer_lse_currency(res, acc)
    dates = [o.date for o in res.ops]
    res.period = (min(dates, default=None), max(dates, default=None))
    snap.as_of = snap.as_of or res.period[1]
    return res


# przybliżone kursy względem PLN – tylko do rozróżnienia walut różniących się o >20% (USD vs GBP vs pensy)
_REF_PLN = {"PLN": 1.0, "USD": 3.9, "EUR": 4.3, "GBP": 5.1, "GBX": 0.051}


def _infer_lse_currency(res: ParseResult, acc: AccountRef):
    """Na LSE ten sam rynek notuje w USD, GBP albo pensach (GBX). Walutę wyznaczamy z transakcji:
    kwota w walucie konta / (ilość × cena) ≈ kurs waluty notowania do waluty konta."""
    import math
    from statistics import median

    ratios: dict[str, list[float]] = {}
    for o in res.ops:
        if o.type in (TxType.BUY, TxType.SELL) and o.symbol and o.symbol.upper().endswith(".UK") and o.quantity and o.price:
            ratios.setdefault(o.symbol, []).append(abs(o.amount) / (o.quantity * o.price))
    for sym, rs in ratios.items():
        r = median(rs)
        base = _REF_PLN.get(acc.currency)
        if not base or r <= 0:
            continue
        best = min(("USD", "GBP", "GBX"), key=lambda c: abs(math.log(r / (_REF_PLN[c] / base))))
        meta = res.instruments.setdefault(sym, {})
        meta["currency"] = "GBP" if best == "GBX" else best
        if best == "GBX":
            res.warnings.append(f"{sym}: notowany w pensach (GBX) – ceny w komentarzach XTB są w pensach")


def _meta(res: ParseResult, key: str, ticker: str, category: str | None, name: str | None):
    asset = CATEGORY.get((category or "").upper())
    meta = res.instruments.setdefault(key, {})
    if asset:
        meta["asset_type"] = asset
    if name and not meta.get("name"):
        meta["name"] = name
    if asset == AssetType.CFD:
        meta["currency"] = None
    else:
        _, suf = xtb_symbol_parts(ticker)
        meta.setdefault("currency", XTB_SUFFIX[suf][1] if suf in XTB_SUFFIX else None)
    meta["ticker"] = ticker


def _parse_cash(res: ParseResult, acc: AccountRef, snap: Snapshot, title: str, rows, hi: int, cols: dict[str, int]):
    def cell(row, key):
        j = cols.get(key)
        return row[j] if j is not None and j < len(row) else None

    for i, row in enumerate(rows[hi + 1:], start=hi + 2):
        ref = f"{title}!{i}"
        typ_raw = cell(row, "type")
        amount = to_float(cell(row, "amount"))
        if _norm(typ_raw) in ("total", "suma", "razem"):
            if amount is not None:
                snap.cash[acc.currency] = round(amount, 2)
            continue
        if typ_raw in (None, "") and amount is None:
            continue
        dt = to_datetime(cell(row, "time"))
        if dt is None or amount is None:
            res.error(ref, f"Nieczytelna data lub kwota: {row}")
            continue
        typ = CASH_TYPES.get(_norm(typ_raw))
        comment = str(cell(row, "comment") or "").strip()
        ticker = str(cell(row, "ticker") or "").strip() or None
        category = str(cell(row, "category") or "").strip() or None
        name = str(cell(row, "name") or "").strip() or None
        ext = str(cell(row, "id") or "").strip().removesuffix(".0")
        if typ is None:
            res.error(ref, f"Nieznany typ operacji XTB: '{typ_raw}' (kwota {amount}, {comment})")
            continue
        if typ == TxType.ADJUSTMENT and "sec fee" in comment.lower():
            typ = TxType.FEE  # korekta opłaty SEC
        if typ == TxType.FEE and abs(amount) < 1e-9:
            continue  # „Sec Fee adj” na 0,00 – nic nie zmienia
        key = instrument_key(ticker, category) if ticker else None
        op = ParsedOp(
            account_key=acc.key, type=typ, date=dt.date(), time=dt, amount=amount, currency=acc.currency,
            symbol=key, description=f"{typ_raw}: {comment}".strip(": "),
            external_id=f"XTB:{acc.number}:{ext}" if ext else None, row=ref,
        )
        if typ in (TxType.BUY, TxType.SELL):
            mt = TRADE_RE.search(comment)
            if not mt or not ticker:
                res.error(ref, f"Nie rozpoznano ilości/ceny w komentarzu: '{comment}'")
                continue
            op.quantity = to_float(mt.group("qty"))
            op.price = to_float(mt.group("price"))
            if mt.group("sym") and mt.group("sym").upper() != ticker.upper():
                res.warnings.append(f"{ref}: ticker w komentarzu ({mt.group('sym')}) różni się od kolumny ({ticker})")
            if (typ == TxType.BUY and amount > 0) or (typ == TxType.SELL and amount < 0):
                res.warnings.append(f"{ref}: nietypowy znak kwoty dla {typ_raw} ({amount})")
            _meta(res, key, ticker, category or "STOCK", name)
        elif key:
            _meta(res, key, ticker, category, name)
        if typ == TxType.ADJUSTMENT:
            res.warnings.append(f"{ref}: korekta ({amount} {acc.currency}, '{comment}') – traktowana jak przepływ zewnętrzny")
        if typ == TxType.TRANSFER and "conversion" not in comment.lower():
            other = re.findall(r"\d{6,}", comment)
            res.warnings.append(
                f"{ref}: przelew {amount} {acc.currency} ({comment}) – jeśli to Twoje inne konto XTB, zaimportuj też jego plik"
                + (f" (konto {', '.join(o for o in other if o != acc.number)})" if other else "")
            )
        res.ops.append(op)


def _parse_open(res: ParseResult, acc: AccountRef, snap: Snapshot, title: str, rows, hi: int, cols: dict[str, int]):
    type_col = next((j for j, c in enumerate(rows[hi]) if _norm(c) in ("type", "typ")), None)

    def cell(row, key):
        j = cols.get(key)
        return row[j] if j is not None and j < len(row) else None

    current_cat: dict[str, str] = {}
    for i, row in enumerate(rows[hi + 1:], start=hi + 2):
        ticker = str(cell(row, "ticker") or "").strip()
        vol = to_float(cell(row, "volume"))
        if not ticker or vol is None:
            continue
        category = str(cell(row, "category") or "").strip()
        side = _norm(row[type_col]) if type_col is not None and type_col < len(row) else ""
        if category and not side:
            # wiersz podsumowania instrumentu (suma wolumenu wszystkich pozycji)
            current_cat[ticker] = category
            key = instrument_key(ticker, category)
            snap.positions[key] = snap.positions.get(key, 0.0) + vol
            val = to_float(cell(row, "value"))
            if val is not None:
                snap.values[key] = snap.values.get(key, 0.0) + val
                snap.value_currency[key] = acc.currency
            _meta(res, key, ticker, category, str(cell(row, "name") or "").strip() or None)
            continue
        cat = current_cat.get(ticker, category)
        px = to_float(cell(row, "current_price"))
        if px is not None:
            snap.prices[instrument_key(ticker, cat)] = px
        if cat.upper() != "CFD":
            continue
        # otwarta pozycja CFD
        pos_id = str(cell(row, "name") or "").strip()
        open_dt = to_datetime(cell(row, "open_time"))
        open_px = to_float(cell(row, "open_price"))
        if not open_dt or open_px is None:
            res.error(f"{title}!{i}", f"Niepełne dane otwartej pozycji CFD: {row}")
            continue
        sign = -1.0 if side in ("sell", "sprzedaż") else 1.0
        key = instrument_key(ticker, "CFD")
        gid = f"XTB:{acc.number}:POS:{pos_id}"
        res.ops.append(ParsedOp(
            account_key=acc.key, type=TxType.CFD_OPEN, date=open_dt.date(), time=open_dt, amount=0.0,
            currency=acc.currency, symbol=key, quantity=vol * sign, price=open_px, group_id=gid,
            external_id=f"{gid}:OPEN", row=f"{title}!{i}", description=f"CFD {side.upper()} {vol} @ {open_px}",
        ))
        res.warnings.append(f"{title}!{i}: otwarta pozycja CFD {ticker} – sprawdź mnożnik (wielkość kontraktu) w Instrumentach")

