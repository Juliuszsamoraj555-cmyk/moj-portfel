import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Render podaje DATABASE_URL w formacie postgres:// – SQLAlchemy wymaga postgresql://
_db_url = os.environ.get("DATABASE_URL", f"sqlite:///{BASE_DIR / 'data' / 'portfel.db'}")
if _db_url.startswith("postgres://"):
    _db_url = "postgresql://" + _db_url[len("postgres://"):]
DATABASE_URL = _db_url

SECRET_KEY = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
FRONTEND_DIST = Path(os.environ.get("FRONTEND_DIST", BASE_DIR.parent / "frontend" / "dist"))

QUOTE_REFRESH_MINUTES = int(os.environ.get("QUOTE_REFRESH_MINUTES", "15"))
MARKET_DATA_PROVIDER = os.environ.get("MARKET_DATA_PROVIDER", "yahoo")  # "yahoo" | "offline"
ENABLE_SCHEDULER = os.environ.get("ENABLE_SCHEDULER", "1") == "1"
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"

SUPPORTED_DISPLAY_CURRENCIES = ["PLN", "USD", "EUR"]

# Stooq (zapasowe źródło notowań) od 2026 r. wymaga klucza API – https://stooq.com/q/d/?get_apikey
STOOQ_API_KEY = os.environ.get("STOOQ_API_KEY", "")
