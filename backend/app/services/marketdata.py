"""Dane rynkowe z Yahoo Finance (API wykresów v8) + cache w bazie."""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta, timezone

import httpx
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..models import Instrument, MarketMeta, PriceHistory, SplitEvent, Transaction
from .symbols import normalize_currency

log = logging.getLogger(__name__)

PIVOT = "PLN"  # wszystkie kursy przechowujemy jako XXX→PLN; pary krzyżowe liczymy przez PLN
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}


def fx_symbol(ccy: str) -> str:
    return f"{ccy}{PIVOT}=X"


class YahooClient:
    BASE = "https://query2.finance.yahoo.com"

    def __init__(self):
        self.client = httpx.Client(headers=HEADERS, timeout=20.0, follow_redirects=True)

    def chart(self, symbol: str, start: date | None = None, range_: str | None = None) -> dict:
        params = {"interval": "1d", "events": "split", "includePrePost": "false"}
        if range_:
            params["range"] = range_
        else:
            params["period1"] = int(datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc).timestamp())
            params["period2"] = int(datetime.now(timezone.utc).timestamp()) + 86400
        r = self.client.get(f"{self.BASE}/v8/finance/chart/{symbol}", params=params)
        r.raise_for_status()
        data = r.json()["chart"]
        if data.get("error"):
            raise ValueError(data["error"].get("description") or str(data["error"]))
        res = data["result"][0]
        meta = res.get("meta", {})
        offset = meta.get("gmtoffset", 0) or 0
        closes: dict[date, float] = {}
        ts = res.get("timestamp") or []
        quote = (res.get("indicators", {}).get("quote") or [{}])[0]
        for t, c in zip(ts, quote.get("close") or []):
            if c is None:
                continue
            d = datetime.fromtimestamp(t + offset, tz=timezone.utc).date()
            closes[d] = float(c)
        splits = []
        for ev in (res.get("events", {}).get("splits") or {}).values():
            d = datetime.fromtimestamp(ev["date"] + offset, tz=timezone.utc).date()
            num, den = ev.get("numerator") or 1, ev.get("denominator") or 1
            if num and den:
                splits.append((d, float(num) / float(den)))
        return {"meta": meta, "closes": closes, "splits": splits}

    def search(self, query: str) -> list[dict]:
        r = self.client.get(f"{self.BASE}/v1/finance/search", params={"q": query, "quotesCount": 8, "newsCount": 0})
        r.raise_for_status()
        return [
            {
                "symbol": q.get("symbol"),
                "name": q.get("longname") or q.get("shortname"),
                "exchange": q.get("exchDisp") or q.get("exchange"),
                "type": q.get("quoteType"),
            }
            for q in r.json().get("quotes", [])
            if q.get("symbol")
        ]


_client: YahooClient | None = None
_refresh_lock = threading.Lock()


def client() -> YahooClient:
    global _client
    if _client is None:
        _client = YahooClient()
    return _client


def _store_chart(db: Session, symbol: str, data: dict, divisor_override: float | None = None):
    meta = data["meta"]
    ccy, divisor = normalize_currency(meta.get("currency"))
    if divisor_override:
        divisor = divisor_override
    mm = db.get(MarketMeta, symbol) or MarketMeta(symbol=symbol)
    mm.currency = ccy
    mm.price_divisor = divisor
    mm.name = meta.get("longName") or meta.get("shortName") or mm.name
    mm.instrument_type = meta.get("instrumentType")
    mm.exchange = meta.get("fullExchangeName") or meta.get("exchangeName")
    mm.error = None
    db.merge(mm)
    existing = {
        p.date: p for p in db.scalars(
            select(PriceHistory).where(PriceHistory.symbol == symbol, PriceHistory.date >= min(data["closes"], default=date.today()))
        )
    }
    for d, c in data["closes"].items():
        v = c / divisor
        if d in existing:
            existing[d].close = v
        else:
            db.add(PriceHistory(symbol=symbol, date=d, close=v))
    for d, ratio in data["splits"]:
        if not db.scalar(select(SplitEvent).where(SplitEvent.symbol == symbol, SplitEvent.date == d)):
            db.add(SplitEvent(symbol=symbol, date=d, ratio=ratio))
    return mm


def update_history(db: Session, symbol: str, start: date) -> MarketMeta:
    mm = db.get(MarketMeta, symbol)
    today = date.today()
    if mm and mm.history_start and mm.history_start <= start and mm.history_until and mm.history_until >= today - timedelta(days=1):
        return mm
    fetch_from = start
    if mm and mm.history_start and mm.history_start <= start and mm.history_until:
        fetch_from = mm.history_until - timedelta(days=7)
    data = client().chart(symbol, start=fetch_from)
    mm = _store_chart(db, symbol, data)
    mm.history_start = min(start, mm.history_start or start)
    mm.history_until = today
    mm.updated_at = datetime.utcnow()
    return mm


def update_quote(db: Session, symbol: str) -> MarketMeta:
    data = client().chart(symbol, range_="5d")
    mm = _store_chart(db, symbol, data)
    meta = data["meta"]
    div = mm.price_divisor or 1.0
    price = meta.get("regularMarketPrice")
    prev = meta.get("previousClose") or meta.get("chartPreviousClose")
    closes = sorted(data["closes"].items())
    if price is not None:
        mt = meta.get("regularMarketTime")
        last_day = datetime.fromtimestamp(mt + (meta.get("gmtoffset") or 0), tz=timezone.utc).date() if mt else None
        earlier = [c for d, c in closes if last_day and d < last_day]
        if earlier:
            prev = earlier[-1]
        mm.last_price = price / div
        mm.previous_close = prev / div if prev else None
        mm.last_time = datetime.utcfromtimestamp(mt) if mt else datetime.utcnow()
    mm.updated_at = datetime.utcnow()
    return mm


def needed_currencies(db: Session) -> set[str]:
    cur = set(config.SUPPORTED_DISPLAY_CURRENCIES)
    cur |= {c for (c,) in db.execute(select(Instrument.currency).distinct()) if c}
    cur |= {c for (c,) in db.execute(select(Transaction.currency).distinct()) if c}
    cur.discard(PIVOT)
    return cur


def first_dates(db: Session) -> dict[int, date]:
    rows = db.execute(
        select(Transaction.instrument_id, Transaction.date).where(Transaction.instrument_id.is_not(None))
    ).all()
    out: dict[int, date] = {}
    for iid, d in rows:
        if iid not in out or d < out[iid]:
            out[iid] = d
    return out


def refresh_all(db: Session, quotes: bool = True) -> dict:
    """Aktualizuje historię i notowania wszystkich instrumentów oraz kursy walut."""
    if config.MARKET_DATA_PROVIDER == "offline":
        return {"skipped": "offline"}
    if not _refresh_lock.acquire(blocking=False):
        return {"skipped": "w toku"}
    errors: dict[str, str] = {}
    ok = 0
    try:
        firsts = first_dates(db)
        all_first = min(firsts.values(), default=date.today()) - timedelta(days=10)
        from .settings import get_setting

        targets: dict[str, date] = {}
        for inst in db.scalars(select(Instrument).where(Instrument.yahoo_symbol.is_not(None))):
            if inst.id in firsts:
                targets[inst.yahoo_symbol] = firsts[inst.id] - timedelta(days=10)
        for sym in get_setting(db, "benchmarks") or []:
            targets.setdefault(sym, all_first)

        def fetch(sym: str, start: date):
            nonlocal ok
            try:
                update_history(db, sym, start)
                if quotes:
                    update_quote(db, sym)
                db.commit()
                ok += 1
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                if sym.endswith("=X"):
                    try:
                        _cross_fx_via_usd(db, sym, start)
                        db.commit()
                        ok += 1
                        return
                    except Exception as exc2:  # noqa: BLE001
                        db.rollback()
                        exc = exc2
                errors[sym] = str(exc)[:300]
                mm = db.get(MarketMeta, sym) or MarketMeta(symbol=sym)
                mm.error = str(exc)[:500]
                mm.updated_at = datetime.utcnow()
                db.merge(mm)
                db.commit()

        for sym, start in targets.items():
            fetch(sym, start)
        # kursy walut: waluty kont, instrumentów, benchmarków i walut prezentacji
        currencies = needed_currencies(db)
        currencies |= {m.currency for m in db.scalars(select(MarketMeta)) if m.currency and not m.symbol.endswith("=X")}
        currencies.discard(PIVOT)
        for ccy in sorted(currencies):
            fetch(fx_symbol(ccy), all_first)
        sync_instruments_from_meta(db)
        from .settings import set_setting

        set_setting(db, "last_refresh", datetime.utcnow().isoformat())
        db.commit()
    finally:
        _refresh_lock.release()
    return {"ok": ok, "errors": errors}


def sync_instruments_from_meta(db: Session):
    """Uzupełnia nazwę i typ (ETF) instrumentów na podstawie danych z Yahoo – nie nadpisuje danych wpisanych ręcznie."""
    metas = {m.symbol: m for m in db.scalars(select(MarketMeta))}
    for inst in db.scalars(select(Instrument).where(Instrument.yahoo_symbol.is_not(None))):
        m = metas.get(inst.yahoo_symbol)
        if not m:
            continue
        if not inst.name and m.name:
            inst.name = m.name
        if inst.asset_type == "STOCK" and (m.instrument_type or "").upper() == "ETF":
            inst.asset_type = "ETF"
    db.commit()


def _cross_fx_via_usd(db: Session, symbol: str, start: date):
    """XXXPLN=X niedostępne → XXXPLN = USDPLN / USDXXX (symbol Yahoo 'XXX=X' to USD→XXX)."""
    ccy = symbol[:3]
    usdpln = client().chart("USDPLN=X", start=start)["closes"]
    usdxxx = client().chart(f"{ccy}=X", start=start)["closes"]
    closes = {d: usdpln[d] / v for d, v in usdxxx.items() if d in usdpln and v}
    if not closes:
        raise ValueError(f"Brak kursu {ccy}/PLN")
    _store_chart(db, symbol, {"meta": {"currency": "PLN"}, "closes": closes, "splits": []})
    mm = db.get(MarketMeta, symbol)
    mm.history_start, mm.history_until = start, date.today()
    last_day = max(closes)
    mm.last_price = closes[last_day]
    mm.last_time = datetime.utcnow()


def maybe_refresh_async():
    """Odświeża dane w tle, jeśli ostatnie odświeżenie było dawniej niż QUOTE_REFRESH_MINUTES temu."""
    from ..db import SessionLocal
    from .settings import get_setting

    db = SessionLocal()
    try:
        last = get_setting(db, "last_refresh")
    finally:
        db.close()
    if last and datetime.utcnow() - datetime.fromisoformat(last) < timedelta(minutes=config.QUOTE_REFRESH_MINUTES):
        return

    def run():
        s = SessionLocal()
        try:
            refresh_all(s)
        except Exception:  # noqa: BLE001
            log.exception("Odświeżanie danych rynkowych nie powiodło się")
        finally:
            s.close()

    threading.Thread(target=run, daemon=True).start()


# ---------------------------------------------------------------- implementacja MarketData dla silnika


class DbMarketData:
    def __init__(self, db: Session, instruments: dict[int, Instrument]):
        self.db = db
        self.instruments = instruments
        self._prices: dict[str, pd.Series] = {}
        self._meta: dict[str, MarketMeta] = {m.symbol: m for m in db.scalars(select(MarketMeta))}

    def _raw(self, symbol: str) -> pd.Series:
        if symbol not in self._prices:
            rows = self.db.execute(
                select(PriceHistory.date, PriceHistory.close).where(PriceHistory.symbol == symbol).order_by(PriceHistory.date)
            ).all()
            s = pd.Series({pd.Timestamp(d): c for d, c in rows}, dtype=float)
            self._prices[symbol] = s
        return self._prices[symbol]

    def price_series(self, instrument_id: int) -> pd.Series:
        inst = self.instruments[instrument_id]
        if not inst.yahoo_symbol:
            return pd.Series(dtype=float)
        s = self._raw(inst.yahoo_symbol).copy()
        if s.empty:
            return s
        # Yahoo koryguje zamknięcia o splity – przywracamy ceny faktyczne z danego dnia
        splits = self.db.scalars(select(SplitEvent).where(SplitEvent.symbol == inst.yahoo_symbol)).all()
        for sp in splits:
            if sp.ratio and sp.ratio > 0:
                s[s.index < pd.Timestamp(sp.date)] *= sp.ratio
        meta = self._meta.get(inst.yahoo_symbol)
        if meta and meta.currency and meta.currency != inst.currency:
            # instrument notowany w innej walucie niż zapisana – przeliczamy na walutę instrumentu
            s = s * self.fx_series(meta.currency, inst.currency).reindex(s.index).ffill().bfill()
        return s

    def last_price(self, instrument_id: int):
        inst = self.instruments[instrument_id]
        meta = self._meta.get(inst.yahoo_symbol) if inst.yahoo_symbol else None
        if not meta or meta.last_price is None:
            return None, None
        last, prev = meta.last_price, meta.previous_close
        if meta.currency and meta.currency != inst.currency:
            fx = self.fx_series(meta.currency, inst.currency)
            r = float(fx.iloc[-1]) if not fx.empty else 1.0
            last, prev = last * r, (prev * r if prev else None)
        return last, prev

    def _to_pivot(self, ccy: str) -> pd.Series:
        if ccy == PIVOT:
            return pd.Series(dtype=float)
        s = self._raw(fx_symbol(ccy)).copy()
        meta = self._meta.get(fx_symbol(ccy))
        if meta and meta.last_price and not s.empty:
            s.loc[pd.Timestamp(date.today())] = meta.last_price
        return s

    def fx_series(self, from_ccy: str, to_ccy: str) -> pd.Series:
        if from_ccy == to_ccy:
            return pd.Series(dtype=float)
        a = self._to_pivot(from_ccy)
        b = self._to_pivot(to_ccy)
        if from_ccy == PIVOT:
            return 1.0 / b if not b.empty else b
        if to_ccy == PIVOT:
            return a
        if a.empty or b.empty:
            return pd.Series(dtype=float)
        idx = a.index.union(b.index)
        return a.reindex(idx).ffill() / b.reindex(idx).ffill()

    def series_for_symbol(self, symbol: str) -> tuple[pd.Series, str | None]:
        """Seria benchmarku (cena zamknięcia skorygowana o splity – do porównań wystarcza)."""
        meta = self._meta.get(symbol)
        s = self._raw(symbol).copy()
        if meta and meta.last_price and not s.empty:
            s.loc[pd.Timestamp(date.today())] = meta.last_price
        return s, meta.currency if meta else None
