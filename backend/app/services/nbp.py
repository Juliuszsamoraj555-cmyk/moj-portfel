"""Średnie kursy NBP do rozliczeń podatkowych (art. 11a ustawy o PIT: kurs z ostatniego dnia roboczego przed dniem
przychodu / kosztu). Tabela A – codziennie (USD, EUR, GBP, SEK…), tabela B – raz w tygodniu (m.in. TWD).

Kursy trzymamy w price_history pod symbolem „NBP:USD” (1 USD = x PLN, data = effectiveDate tabeli).
Gdy API NBP jest niedostępne, kalkulator używa kursów rynkowych i wyraźnie to oznacza.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..models import PriceHistory
from .settings import get_setting, set_setting

log = logging.getLogger(__name__)
API = "https://api.nbp.pl/api/exchangerates/rates/{table}/{code}/{start}/{end}/"


def symbol(ccy: str) -> str:
    return f"NBP:{ccy.upper()}"


def _fetch(ccy: str, start: date, end: date) -> dict[date, float]:
    out: dict[date, float] = {}
    with httpx.Client(timeout=20.0, headers={"Accept": "application/json"}) as c:
        for table in ("a", "b"):
            cur, ok = start, False
            while cur <= end:
                chunk_end = min(cur + timedelta(days=360), end)  # NBP: maks. 367 dni w zapytaniu
                r = c.get(API.format(table=table, code=ccy.lower(), start=cur.isoformat(), end=chunk_end.isoformat()),
                          params={"format": "json"})
                if r.status_code == 200:
                    ok = True
                    for row in r.json().get("rates", []):
                        out[date.fromisoformat(row["effectiveDate"])] = float(row["mid"])
                elif r.status_code != 404:  # 404 = brak notowań w tym okresie / brak waluty w tabeli
                    r.raise_for_status()
                cur = chunk_end + timedelta(days=1)
            if ok:
                return out
    if not out:
        raise ValueError(f"NBP nie publikuje kursu {ccy} w tabelach A ani B")
    return out


def ensure(db: Session, currencies: set[str], start: date, end: date) -> dict[str, str]:
    """Dociąga brakujące kursy NBP. Zwraca {waluta: błąd} dla walut, których nie udało się pobrać."""
    errors: dict[str, str] = {}
    if config.MARKET_DATA_PROVIDER == "offline":
        return {c: "tryb offline" for c in currencies if c != "PLN"}
    cache = get_setting(db, "nbp_cache", {}) or {}
    start = start - timedelta(days=14)  # kurs „dnia poprzedniego” może przypadać przed początkiem okresu
    end = min(end, date.today())
    for ccy in sorted(c for c in currencies if c and c != "PLN"):
        have = cache.get(ccy)
        lo, hi = (date.fromisoformat(have[0]), date.fromisoformat(have[1])) if have else (None, None)
        ranges = []
        if lo is None:
            ranges.append((start, end))
        else:
            if start < lo:
                ranges.append((start, lo))
            if end > hi:
                ranges.append((hi - timedelta(days=7), end))  # zakładka: tabela B wychodzi raz w tygodniu
        if not ranges:
            continue
        try:
            rates: dict[date, float] = {}
            for a, b in ranges:
                rates.update(_fetch(ccy, a, b))
            existing = {p.date: p for p in db.scalars(select(PriceHistory).where(PriceHistory.symbol == symbol(ccy)))}
            for d, v in rates.items():
                if d in existing:
                    existing[d].close = v
                else:
                    db.add(PriceHistory(symbol=symbol(ccy), date=d, close=v))
            cache[ccy] = [min(start, lo or start).isoformat(), max(end, hi or end).isoformat()]
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            errors[ccy] = str(exc)[:200]
            log.warning("NBP %s: %s", ccy, exc)
    set_setting(db, "nbp_cache", cache)
    db.commit()
    return errors


def load(db: Session, currencies: set[str]) -> dict[str, list[tuple[date, float]]]:
    out = {}
    for ccy in currencies:
        if ccy == "PLN":
            continue
        rows = db.execute(select(PriceHistory.date, PriceHistory.close).where(PriceHistory.symbol == symbol(ccy))
                          .order_by(PriceHistory.date)).all()
        if rows:
            out[ccy] = [(d, v) for d, v in rows]
    return out
