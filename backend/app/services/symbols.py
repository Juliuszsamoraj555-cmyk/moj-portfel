"""Mapowanie symboli brokerów na symbole Yahoo Finance oraz waluty rynków."""
from __future__ import annotations

import re

# sufiks XTB → (sufiks Yahoo, waluta notowań)
XTB_SUFFIX = {
    "US": ("", "USD"),
    "PL": (".WA", "PLN"),
    "DE": (".DE", "EUR"),
    "UK": (".L", "GBP"),
    "FR": (".PA", "EUR"),
    "NL": (".AS", "EUR"),
    "BE": (".BR", "EUR"),
    "ES": (".MC", "EUR"),
    "IT": (".MI", "EUR"),
    "PT": (".LS", "EUR"),
    "IE": (".IR", "EUR"),
    "FI": (".HE", "EUR"),
    "AT": (".VI", "EUR"),
    "CH": (".SW", "CHF"),
    "DK": (".CO", "DKK"),
    "SE": (".ST", "SEK"),
    "NO": (".OL", "NOK"),
    "CZ": (".PR", "CZK"),
    "HU": (".BD", "HUF"),
    "JP": (".T", "JPY"),
    "HK": (".HK", "HKD"),
    "TW": (".TW", "TWD"),
    "CN": (".SS", "CNY"),
    "AU": (".AX", "AUD"),
    "CA": (".TO", "CAD"),
}

# giełda notowania (IBKR "Listing Exch") → sufiks Yahoo
IBKR_EXCHANGE = {
    "NASDAQ": "", "NYSE": "", "ARCA": "", "AMEX": "", "BATS": "", "NYSEARCA": "", "PINK": "", "IEX": "",
    "IBIS": ".DE", "IBIS2": ".DE", "XETRA": ".DE", "FWB": ".F", "FWB2": ".F", "SWB": ".SG", "GETTEX": ".MU",
    "LSE": ".L", "LSEETF": ".L", "LSEIOB1": ".IL",
    "SBF": ".PA", "AEB": ".AS", "ENEXT.BE": ".BR", "BVL": ".LS", "ISED": ".IR",
    "BVME": ".MI", "BVME.ETF": ".MI", "BM": ".MC",
    "EBS": ".SW", "VIRTX": ".SW",
    "SFB": ".ST", "KFX": ".CO", "OSE": ".OL", "HEX": ".HE", "VSE": ".VI", "PRA": ".PR", "BUX": ".BD",
    "WSE": ".WA",
    "TSEJ": ".T", "SEHK": ".HK", "SEHKNTL": ".SS", "SEHKSZSE": ".SZ", "SSE": ".SS", "SZSE": ".SZ",
    "TWSE": ".TW", "TPEX": ".TWO",
    "ASX": ".AX", "TSE": ".TO", "VENTURE": ".V", "SGX": ".SI", "KSE": ".KS", "NSE": ".NS",
}

SUBUNIT_CURRENCIES = {"GBp": ("GBP", 100.0), "GBX": ("GBP", 100.0), "ZAc": ("ZAR", 100.0), "ILA": ("ILS", 100.0)}


def xtb_symbol_parts(symbol: str) -> tuple[str, str | None]:
    """'AAPL.US' → ('AAPL', 'US'); 'US500' → ('US500', None); 'VWCE.DE_9' → ('VWCE', 'DE')."""
    s = symbol.strip()
    s = re.sub(r"_\d+$", "", s)
    if "." in s:
        base, suf = s.rsplit(".", 1)
        return base, suf.upper()
    return s, None


def xtb_is_cfd(symbol: str) -> bool:
    """Heurystyka: symbol bez sufiksu rynku (US500, EURUSD, OIL) lub z sufiksem _N to w XTB zazwyczaj CFD.

    Ostateczny typ można zmienić ręcznie w widoku Instrumenty.
    """
    if re.search(r"_\d+$", symbol.strip()):
        return True
    _, suf = xtb_symbol_parts(symbol)
    return suf is None or suf not in XTB_SUFFIX


def xtb_to_yahoo(symbol: str) -> tuple[str | None, str | None]:
    base, suf = xtb_symbol_parts(symbol)
    if suf and suf in XTB_SUFFIX:
        ysuf, ccy = XTB_SUFFIX[suf]
        if ysuf == ".HK":
            base = base.zfill(4)
        return base.replace(" ", "-") + ysuf, ccy
    return None, None


def ibkr_to_yahoo(symbol: str, exchange: str | None) -> str:
    sym = symbol.strip()
    suf = IBKR_EXCHANGE.get((exchange or "").upper(), "")
    if suf in ("", None):
        # BRK B → BRK-B, BF.B → BF-B (konwencja Yahoo dla klas akcji w USA)
        sym = sym.replace(" ", "-").replace(".", "-")
    else:
        sym = sym.replace(" ", "-")
        if suf == ".HK":
            sym = sym.zfill(4)
        if suf == ".L" and sym.endswith("."):
            sym = sym[:-1]
    return sym + suf


def normalize_currency(ccy: str | None) -> tuple[str | None, float]:
    if not ccy:
        return None, 1.0
    if ccy in SUBUNIT_CURRENCIES:
        return SUBUNIT_CURRENCIES[ccy]
    return ccy.upper(), 1.0
