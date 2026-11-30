"""Import eksportu historii konta XTB (xStation, plik .xlsx, wersja PL i EN).

Źródłem prawdy dla gotówki i akcji/ETF jest arkusz operacji gotówkowych (Cash operations).
Arkusze pozycji służą do: (1) odtworzenia historii pozycji CFD, (2) uzgodnienia stanu otwartych pozycji.

UWAGA: format zweryfikować na przykładowym pliku (docs/requirements.md, sekcja 8).
"""
from __future__ import annotations

import re
from io import BytesIO

from openpyxl import load_workbook

from ..models import AssetType, TxType
from ..services.symbols import XTB_SUFFIX, xtb_is_cfd, xtb_symbol_parts
from .base import AccountRef, ParsedOp, ParseResult, Snapshot, to_datetime, to_float

# typ operacji (małe litery) → typ wewnętrzny
CASH_TYPES = {
    # EN
    "deposit": TxType.DEPOSIT,
    "withdrawal": TxType.WITHDRAWAL,
    "stock purchase": TxType.BUY,
    "stocks/etf purchase": TxType.BUY,
    "stock sale": TxType.SELL,
    "stocks/etf sale": TxType.SELL,
    "dividend": TxType.DIVIDEND,
    "divident": TxType.DIVIDEND,
    "withholding tax": TxType.WITHHOLDING_TAX,
    "free-funds interest": TxType.INTEREST,
    "free funds interest": TxType.INTEREST,
    "free-funds interest tax": TxType.INTEREST_TAX,
    "free funds interest tax": TxType.INTEREST_TAX,
    "close trade": TxType.CFD_RESULT,
    "profit/loss": TxType.CFD_RESULT,
    "swap": TxType.CFD_SWAP,
    "rollover": TxType.CFD_SWAP,
    "commission": TxType.FEE,
    "sec fee": TxType.FEE,
    "tax ifft": TxType.FEE,
    "ftt": TxType.FEE,
    "fee": TxType.FEE,
    "transfer": TxType.TRANSFER,
    "subaccount transfer": TxType.TRANSFER,
    "adjustment": TxType.ADJUSTMENT,
    "correction": TxType.ADJUSTMENT,
    # PL
    "wpłata": TxType.DEPOSIT,
    "wypłata": TxType.WITHDRAWAL,
    "zakup akcji/etf": TxType.BUY,
    "zakup akcji": TxType.BUY,
    "sprzedaż akcji/etf": TxType.SELL,
    "sprzedaż akcji": TxType.SELL,
    "dywidenda": TxType.DIVIDEND,
    "podatek od dywidend": TxType.WITHHOLDING_TAX,
    "podatek u źródła": TxType.WITHHOLDING_TAX,
    "odsetki od wolnych środków": TxType.INTEREST,
    "odsetki": TxType.INTEREST,
    "podatek od odsetek": TxType.INTEREST_TAX,
    "podatek od odsetek od wolnych środków": TxType.INTEREST_TAX,
    "zamknięcie pozycji": TxType.CFD_RESULT,
    "zysk/strata": TxType.CFD_RESULT,
    "punkty swapowe": TxType.CFD_SWAP,
    "prowizja": TxType.FEE,
    "opłata": TxType.FEE,
    "przelew": TxType.TRANSFER,
    "transfer między subkontami": TxType.TRANSFER,
    "korekta": TxType.ADJUSTMENT,
}

COLS = {
    "id": ["id"],
    "type": ["type", "typ"],
    "time": ["time", "czas", "data", "date"],
    "comment": ["comment", "komentarz"],
    "symbol": ["symbol", "instrument"],
    "amount": ["amount", "kwota"],
    "position": ["position", "pozycja"],
    "volume": ["volume", "wolumen", "ilość"],
    "open_time": ["open time", "czas otwarcia"],
    "open_price": ["open price", "cena otwarcia"],
    "close_time": ["close time", "czas zamknięcia"],
    "close_price": ["close price", "cena zamknięcia"],
}

TRADE_RE = re.compile(r"(OPEN|CLOSE)\s+(BUY|SELL)\s+([\d.,]+)(?:\s*/\s*([\d.,]+))?\s*@\s*([\d.,]+)", re.I)


def _norm(v) -> str:
    return str(v).strip().lower() if v is not None else ""


def _find_header(rows: list[tuple], required: list[str]) -> tuple[int, dict[str, int]] | None:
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


def _meta(rows: list[tuple]) -> dict[str, object]:
    """Metadane z górnej części arkusza: etykiety w wierszu, wartości w wierszu poniżej."""
    labels = {
        "account": ["account", "rachunek", "konto", "numer rachunku"],
        "currency": ["currency", "waluta"],
        "balance": ["balance", "saldo"],
    }
    out: dict[str, object] = {}
    for i, row in enumerate(rows[:15]):
        for j, c in enumerate(row):
            n = _norm(c)
            for key, names in labels.items():
                if n in names and key not in out:
                    below = rows[i + 1][j] if i + 1 < len(rows) and j < len(rows[i + 1]) else None
                    right = row[j + 1] if j + 1 < len(row) else None
                    out[key] = below if below not in (None, "") else right
    return out


def parse(content: bytes, filename: str) -> ParseResult:
    res = ParseResult(broker="XTB")
    try:
        wb = load_workbook(BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        res.error("plik", f"Nie można odczytać pliku xlsx: {exc}")
        return res

    sheets = {ws.title: [tuple(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}
    meta: dict[str, object] = {}
    for rows in sheets.values():
        for k, v in _meta(rows).items():
            meta.setdefault(k, v)

    number = str(meta.get("account") or "").strip()
    if number.endswith(".0"):
        number = number[:-2]
    currency = str(meta.get("currency") or "").strip().upper()
    if not number or len(currency) != 3:
        m = re.search(r"(\d{5,})", filename)
        number = number or (m.group(1) if m else "")
        res.error("nagłówek", "Nie znaleziono numeru rachunku lub waluty w pliku – uzupełnij przy imporcie")
    acc = AccountRef("XTB", number or "XTB", currency or "PLN", name=f"XTB {currency} {number}")
    res.accounts[acc.key] = acc
    snap = Snapshot()
    res.snapshots[acc.key] = snap
    bal = to_float(meta.get("balance"))
    if bal is not None:
        snap.cash[acc.currency] = bal

    cash_found = False
    for title, rows in sheets.items():
        t = title.lower()
        if "cash" in t or "gotówk" in t or "operacje" in t:
            hdr = _find_header(rows, ["type", "time", "amount"])
            if hdr:
                cash_found = True
                _parse_cash(res, acc, title, rows, *hdr)
        elif "open" in t or "otwart" in t:
            hdr = _find_header(rows, ["symbol", "volume", "open_time", "open_price"])
            if hdr:
                _parse_positions(res, acc, title, rows, *hdr, closed=False)
        elif "closed" in t or "zamknięt" in t:
            hdr = _find_header(rows, ["symbol", "volume", "open_time", "open_price", "close_time"])
            if hdr:
                _parse_positions(res, acc, title, rows, *hdr, closed=True)
        else:
            res.warnings.append(f"Pominięto arkusz '{title}'")
    if not cash_found:
        res.error("plik", "Nie znaleziono arkusza operacji gotówkowych (Cash operations / Operacje gotówkowe)")

    dates = [o.date for o in res.ops]
    res.period = (min(dates, default=None), max(dates, default=None))
    snap.as_of = res.period[1]
    return res


def _instrument_meta(res: ParseResult, symbol: str):
    if symbol in res.instruments:
        return
    cfd = xtb_is_cfd(symbol)
    _, suf = xtb_symbol_parts(symbol)
    res.instruments[symbol] = {
        "asset_type": AssetType.CFD if cfd else None,
        "currency": XTB_SUFFIX[suf][1] if suf in XTB_SUFFIX else None,
    }


def _parse_cash(res: ParseResult, acc: AccountRef, title: str, rows, hi: int, cols: dict[str, int]):
    def cell(row, key):
        j = cols.get(key)
        return row[j] if j is not None and j < len(row) else None

    for i, row in enumerate(rows[hi + 1:], start=hi + 2):
        ref = f"{title}!{i}"
        typ_raw = cell(row, "type")
        amount = to_float(cell(row, "amount"))
        if typ_raw in (None, "") and amount is None:
            continue
        if _norm(cell(row, "id")) in ("total", "suma") or _norm(typ_raw) in ("total", "suma"):
            continue
        dt = to_datetime(cell(row, "time"))
        if dt is None or amount is None:
            if _norm(typ_raw) or amount is not None:
                res.error(ref, f"Nieczytelna data lub kwota: {row}")
            continue
        typ = CASH_TYPES.get(_norm(typ_raw))
        comment = str(cell(row, "comment") or "").strip()
        symbol = str(cell(row, "symbol") or "").strip() or None
        ext = cell(row, "id")
        ext_id = f"XTB:{acc.number}:{str(ext).strip().removesuffix('.0')}" if ext not in (None, "") else None
        if typ is None:
            res.error(ref, f"Nieznany typ operacji XTB: '{typ_raw}' (kwota {amount}, {comment})")
            continue
        op = ParsedOp(
            account_key=acc.key, type=typ, date=dt.date(), time=dt, amount=amount, currency=acc.currency,
            symbol=symbol, description=f"{typ_raw}: {comment}".strip(": "), external_id=ext_id, row=ref,
        )
        if typ in (TxType.BUY, TxType.SELL):
            m = TRADE_RE.search(comment)
            if not m or not symbol:
                res.error(ref, f"Nie rozpoznano ilości/ceny w komentarzu: '{comment}'")
                continue
            op.quantity = to_float(m.group(3))
            op.price = to_float(m.group(5))
            if (typ == TxType.BUY and amount > 0) or (typ == TxType.SELL and amount < 0):
                res.warnings.append(f"{ref}: nietypowy znak kwoty dla {typ_raw} ({amount}) – sprawdź (korekta?)")
            _instrument_meta(res, symbol)
            res.instruments[symbol]["asset_type"] = AssetType.STOCK  # zakup za gotówkę = papier rzeczywisty
        elif typ in (TxType.DIVIDEND, TxType.WITHHOLDING_TAX, TxType.CFD_RESULT, TxType.CFD_SWAP) and symbol:
            _instrument_meta(res, symbol)
        elif typ == TxType.ADJUSTMENT:
            res.warnings.append(f"{ref}: korekta salda ({amount} {acc.currency}, '{comment}') – traktowana jak przepływ zewnętrzny")
        res.ops.append(op)


def _parse_positions(res: ParseResult, acc: AccountRef, title: str, rows, hi: int, cols: dict[str, int], closed: bool):
    snap = res.snapshots[acc.key]
    type_col = cols.get("type")

    def cell(row, key):
        j = cols.get(key)
        return row[j] if j is not None and j < len(row) else None

    for i, row in enumerate(rows[hi + 1:], start=hi + 2):
        ref = f"{title}!{i}"
        symbol = str(cell(row, "symbol") or "").strip()
        vol = to_float(cell(row, "volume"))
        if not symbol or vol is None or _norm(symbol) in ("total", "suma"):
            continue
        side = _norm(row[type_col]) if type_col is not None and type_col < len(row) else "buy"
        sign = -1.0 if side in ("sell", "sprzedaż") else 1.0
        if not xtb_is_cfd(symbol):
            if not closed:
                snap.positions[symbol] = snap.positions.get(symbol, 0.0) + vol * sign
            continue
        _instrument_meta(res, symbol)
        pos_id = str(cell(row, "position") or "").strip().removesuffix(".0")
        open_dt = to_datetime(cell(row, "open_time"))
        open_px = to_float(cell(row, "open_price"))
        if not pos_id or open_dt is None or open_px is None:
            res.error(ref, f"Niepełne dane pozycji CFD: {row}")
            continue
        gid = f"XTB:{acc.number}:POS:{pos_id}"
        res.ops.append(ParsedOp(
            account_key=acc.key, type=TxType.CFD_OPEN, date=open_dt.date(), time=open_dt, amount=0.0,
            currency=acc.currency, symbol=symbol, quantity=vol * sign, price=open_px, group_id=gid,
            external_id=f"{gid}:OPEN", row=ref, description=f"CFD {side.upper()} {vol} @ {open_px}",
        ))
        if closed:
            close_dt = to_datetime(cell(row, "close_time"))
            if close_dt is None:
                res.error(ref, "Brak czasu zamknięcia pozycji CFD")
                continue
            res.ops.append(ParsedOp(
                account_key=acc.key, type=TxType.CFD_CLOSE, date=close_dt.date(), time=close_dt, amount=0.0,
                currency=acc.currency, symbol=symbol, quantity=vol * sign, price=to_float(cell(row, "close_price")),
                group_id=gid, external_id=f"{gid}:CLOSE", row=ref,
            ))
        else:
            snap.positions[symbol] = snap.positions.get(symbol, 0.0) + vol * sign
