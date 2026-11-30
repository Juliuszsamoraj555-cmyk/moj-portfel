import json

from sqlalchemy.orm import Session

from ..models import Setting

BENCHMARKS = [
    {"symbol": "^GSPC", "name": "S&P 500"},
    {"symbol": "^SP500TR", "name": "S&P 500 Total Return"},
    {"symbol": "^NDX", "name": "Nasdaq 100"},
    {"symbol": "^DJI", "name": "Dow Jones Industrial"},
    {"symbol": "URTH", "name": "MSCI World (ETF iShares URTH)"},
    {"symbol": "ACWI", "name": "MSCI ACWI (ETF iShares ACWI)"},
    {"symbol": "EUNL.DE", "name": "MSCI World (ETF iShares EUNL, EUR)"},
    {"symbol": "VWCE.DE", "name": "FTSE All-World (ETF Vanguard VWCE, EUR)"},
    {"symbol": "^STOXX50E", "name": "Euro Stoxx 50"},
    {"symbol": "^STOXX", "name": "STOXX Europe 600"},
    {"symbol": "^GDAXI", "name": "DAX"},
    {"symbol": "^FTSE", "name": "FTSE 100"},
    {"symbol": "^FCHI", "name": "CAC 40"},
    {"symbol": "ETFBW20TR.WA", "name": "WIG20TR (ETF Beta)"},
    {"symbol": "^N225", "name": "Nikkei 225"},
    {"symbol": "^HSI", "name": "Hang Seng"},
    {"symbol": "000001.SS", "name": "Shanghai Composite"},
    {"symbol": "^TWII", "name": "TAIEX (Tajwan)"},
    {"symbol": "EEM", "name": "MSCI Emerging Markets (ETF iShares EEM)"},
]

DEFAULTS = {
    "display_currency": "PLN",
    "include": {"dividends": True, "interest": True, "fees": True, "cfd": True},
    "risk_free_rate": 0.04,
    "benchmarks": ["^GSPC", "URTH", "ETFBW20TR.WA"],
    "custom_benchmarks": [],
    "default_return_method": "mwr",
}


def get_setting(db: Session, key: str, default=None):
    row = db.get(Setting, key)
    if row is None:
        return DEFAULTS.get(key, default)
    return json.loads(row.value)


def set_setting(db: Session, key: str, value):
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=json.dumps(value)))
    else:
        row.value = json.dumps(value)


def public_settings(db: Session) -> dict:
    return {k: get_setting(db, k) for k in DEFAULTS}


def benchmark_catalog(db: Session) -> list[dict]:
    custom = get_setting(db, "custom_benchmarks") or []
    return BENCHMARKS + [{"symbol": s, "name": s} for s in custom if s not in {b["symbol"] for b in BENCHMARKS}]
