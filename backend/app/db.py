from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from . import config


class Base(DeclarativeBase):
    pass


def _make_engine(url: str):
    if url.startswith("sqlite"):
        path = url.replace("sqlite:///", "", 1)
        if path and path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url, pool_pre_ping=True)


engine = _make_engine(config.DATABASE_URL)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db(bind=None):
    from . import models  # noqa: F401  (rejestracja tabel)

    Base.metadata.create_all(bind=bind or engine)
    _add_missing_columns(bind or engine)


# kolumny dodane po pierwszym wdrożeniu: (tabela, kolumna, typ SQL) – create_all nie zmienia istniejących tabel
_NEW_COLUMNS = [
    ("market_meta", "source", "VARCHAR(16)"),
    ("market_meta", "quote_checked_at", "TIMESTAMP"),
]


def _add_missing_columns(eng):
    from sqlalchemy import inspect, text

    insp = inspect(eng)
    with eng.begin() as conn:
        for table, col, typ in _NEW_COLUMNS:
            if table in insp.get_table_names() and col not in {c["name"] for c in insp.get_columns(table)}:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {typ}"))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
