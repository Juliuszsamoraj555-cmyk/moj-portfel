"""Dane rynkowe: CO pobieramy i KIEDY. Klienty HTTP – services/providers.py, godziny giełd – services/markets.py.

Zasady (oszczędne odpytywanie):
  * śledzimy tylko symbole potrzebne do wyceny: instrumenty w portfelu (ilość ≠ 0), wybrane benchmarki
    i kursy walut faktycznie używanych walut;
  * instrumenty już sprzedane: historia cen tylko do daty ostatniej operacji – pobrana raz, potem nie pytamy;
  * historia dzienna: jedno zapytanie na symbol, tylko gdy brakuje zakończonej sesji (raz dziennie po zamknięciu);
  * bieżące kursy: zbiorczo, wyłącznie dla symboli, których giełda ma teraz sesję (+20 min na kurs zamknięcia),
    albo gdy nie mamy jeszcze kursu zamknięcia ostatniej sesji (np. aplikacja spała);
  * Yahoo odmawia → zapasowo Stooq.
"""
from __future__ import annotations

import logging
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..models import Account, Instrument, MarketMeta, PriceHistory, SplitEvent, Transaction, TxType
from . import markets
from .providers import STOOQ_INDEX, RateLimited, SourceError, counter, quote_from_meta, stooq, yahoo
from .symbols import normalize_currency

log = logging.getLogger(__name__)

PIVOT = "PLN"  # wszystkie kursy przechowujemy jako XXX→PLN; pary krzyżowe liczymy przez PLN
_refresh_lock = threading.Lock()


def fx_symbol(ccy: str) -> str:
    return f"{ccy}{PIVOT}=X"


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _naive(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------- co śledzimy


@dataclass
class Plan:
    history: dict[str, tuple[date, date]] = field(default_factory=dict)  # symbol → (od, wymagane do)
    quotes: list[str] = field(default_factory=list)
    tracked: dict[str, str] = field(default_factory=dict)  # symbol → powód (portfel / benchmark / waluta / historia)
    closed_markets: list[str] = field(default_factory=list)  # symbole pominięte, bo giełda zamknięta


def holdings(db: Session) -> tuple[set[int], dict[int, date], dict[int, date]]:
    """(instrumenty z ilością ≠ 0, data pierwszej operacji, data ostatniej operacji)."""
    qty: dict[int, float] = defaultdict(float)
    cfd: dict[str, tuple[int, float]] = {}
    first: dict[int, date] = {}
    last: dict[int, date] = {}
    sign = {TxType.BUY: 1, TxType.SECURITY_IN: 1, TxType.SELL: -1, TxType.SECURITY_OUT: -1}
    for t in db.scalars(select(Transaction).where(Transaction.instrument_id.is_not(None))):
        iid = t.instrument_id
        first[iid] = min(first.get(iid, t.date), t.date)
        last[iid] = max(last.get(iid, t.date), t.date)
        if t.type in sign:
            qty[iid] += sign[t.type] * abs(t.quantity or 0)
        elif t.type == TxType.CORPORATE_ACTION:
            qty[iid] += t.quantity or 0
        elif t.type == TxType.CFD_OPEN:
            cfd[t.group_id or str(t.id)] = (iid, t.quantity or 0)
        elif t.type == TxType.CFD_CLOSE:
            cfd.pop(t.group_id or str(t.id), None)
    held = {iid for iid, q in qty.items() if abs(q) > 1e-9} | {iid for iid, q in cfd.values() if abs(q) > 1e-9}
    return held, first, last


def build_plan(db: Session, now: datetime | None = None, force: bool = False, extra: tuple[str, ...] = ()) -> Plan:
    from .settings import get_setting

    now = now or datetime.now(timezone.utc)
    plan = Plan()
    metas = {m.symbol: m for m in db.scalars(select(MarketMeta))}
    held, first, last = holdings(db)
    start_all = min(first.values(), default=date.today() - timedelta(days=5 * 365)) - timedelta(days=10)
    live: set[str] = set()
    currencies: set[str] = set(config.SUPPORTED_DISPLAY_CURRENCIES)

    closed_ccy_until: dict[str, date] = {}  # waluty wyłącznie zamkniętych pozycji: historia kursu do ostatniej operacji
    for inst in db.scalars(select(Instrument)):
        if inst.id not in first:
            continue
        if inst.id in held:
            currencies.add(inst.currency)
        elif inst.currency:
            closed_ccy_until[inst.currency] = max(last[inst.id], closed_ccy_until.get(inst.currency, last[inst.id]))
        if not inst.yahoo_symbol:
            continue
        sym = inst.yahoo_symbol
        start = first[inst.id] - timedelta(days=10)
        if inst.id in held:
            live.add(sym)
            plan.tracked[sym] = "portfel"
            until = markets.last_session_date(markets.exchange_for(sym), now)
        else:
            plan.tracked.setdefault(sym, "historia (pozycja zamknięta)")
            until = min(last[inst.id], markets.last_session_date(markets.exchange_for(sym), now))
        prev = plan.history.get(sym)
        plan.history[sym] = (min(start, prev[0]) if prev else start, max(until, prev[1]) if prev else until)

    for sym in list(get_setting(db, "benchmarks") or []) + list(extra):
        live.add(sym)
        plan.tracked.setdefault(sym, "benchmark")
        plan.history.setdefault(sym, (start_all, markets.last_session_date(markets.exchange_for(sym), now)))
        if metas.get(sym) and metas[sym].currency:
            currencies.add(metas[sym].currency)

    currencies |= {a.currency for a in db.scalars(select(Account))}
    currencies |= {c for (c,) in db.execute(select(Transaction.currency).distinct()) if c}
    currencies.discard(PIVOT)
    for ccy in sorted(c for c in currencies if c and len(c) == 3):
        sym = fx_symbol(ccy)
        live.add(sym)
        plan.tracked[sym] = "waluta"
        plan.history[sym] = (start_all, markets.last_session_date(markets.exchange_for(sym), now))
    for ccy, until in closed_ccy_until.items():
        if ccy in currencies or ccy == PIVOT or len(ccy) != 3:
            continue
        sym = fx_symbol(ccy)  # tylko historia, bez bieżących kursów
        plan.tracked[sym] = "historia (waluta zamkniętej pozycji)"
        plan.history[sym] = (start_all, min(until, markets.last_session_date(markets.exchange_for(sym), now)))

    # historia: tylko gdy brakuje dni
    for sym, (start, until) in list(plan.history.items()):
        mm = metas.get(sym)
        if mm and mm.history_start and mm.history_start <= start and mm.history_until and mm.history_until >= until:
            del plan.history[sym]

    # bieżące kursy: tylko otwarte rynki, albo brak kursu zamknięcia ostatniej sesji
    for sym in sorted(live):
        ex = markets.exchange_for(sym)
        mm = metas.get(sym)
        checked = _utc(mm.quote_checked_at) if mm else None
        if force or markets.is_open(ex, now) or checked is None or checked < markets.last_close(ex, now):
            plan.quotes.append(sym)
        else:
            plan.closed_markets.append(sym)
    return plan


# ---------------------------------------------------------------- zapis do bazy


def _meta(db: Session, symbol: str) -> MarketMeta:
    mm = db.get(MarketMeta, symbol)
    if mm is None:
        mm = MarketMeta(symbol=symbol)
        db.add(mm)
        db.flush()  # bez tego kolejne db.get() nie widzi rekordu i powstaje duplikat klucza
    return mm


def _store_closes(db: Session, symbol: str, closes: dict[date, float], divisor: float):
    if not closes:
        return
    existing = {p.date: p for p in db.scalars(
        select(PriceHistory).where(PriceHistory.symbol == symbol, PriceHistory.date >= min(closes)))}
    for d, c in closes.items():
        v = c / divisor
        if d in existing:
            existing[d].close = v
        else:
            db.add(PriceHistory(symbol=symbol, date=d, close=v))


def _known_splits(db: Session, symbol: str) -> set[date]:
    return {s.date for s in db.scalars(select(SplitEvent).where(SplitEvent.symbol == symbol))}


def fetch_history(db: Session, symbol: str, start: date, until: date) -> str:
    """Uzupełnia historię dzienną. Zwraca źródło ('yahoo' / 'stooq' / 'cross')."""
    mm = _meta(db, symbol)
    have = mm.history_start is not None and mm.history_start <= start and mm.history_until is not None
    fetch_from = (mm.history_until - timedelta(days=7)) if have else start
    errors = []
    if yahoo().available():
        try:
            data = yahoo().chart(symbol, start=fetch_from)
            known = _known_splits(db, symbol)
            new_split = [d for d, _ in data["splits"] if d not in known]
            if new_split and have:
                # nowy split: Yahoo przeliczył całą historię wstecz – pobieramy ją ponownie w całości
                fetch_from = min(mm.history_start, start)
                data = yahoo().chart(symbol, start=fetch_from)
            meta = data["meta"]
            ccy, divisor = normalize_currency(meta.get("currency"))
            mm.currency, mm.price_divisor = ccy or mm.currency, divisor
            mm.name = meta.get("longName") or meta.get("shortName") or mm.name
            mm.instrument_type = meta.get("instrumentType") or mm.instrument_type
            mm.exchange = meta.get("fullExchangeName") or meta.get("exchangeName") or mm.exchange
            _store_closes(db, symbol, data["closes"], divisor)
            for d, ratio in data["splits"]:
                if d not in known:
                    db.add(SplitEvent(symbol=symbol, date=d, ratio=ratio))
            source = "yahoo"
        except (RateLimited, SourceError, Exception) as exc:  # noqa: BLE001
            errors.append(str(exc))
            source = None
    else:
        errors.append("Yahoo wstrzymane po odmowach 429")
        source = None
    if source is None and symbol.endswith("=X") and yahoo().available():
        try:
            _cross_fx_via_usd(db, symbol, fetch_from)
            source = "cross"
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
    stooq_history_ok = symbol.endswith("=X") or symbol.startswith("^") or symbol.upper() in STOOQ_INDEX
    if source is None and not stooq_history_ok:
        # Stooq domyślnie koryguje ceny akcji/ETF o dywidendy – taka historia zawyżałaby wynik (dywidendy liczone
        # podwójnie). Dla akcji bierzemy ze Stooq tylko bieżące kursy, historię – wyłącznie z Yahoo.
        errors.append("Stooq: historia akcji/ETF pominięta (ceny skorygowane o dywidendy)")
    if source is None and stooq_history_ok and stooq().available():
        try:
            closes = stooq().daily(symbol, fetch_from)
            _store_closes(db, symbol, closes, mm.price_divisor or 1.0)
            source = "stooq"
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
    if source is None:
        raise SourceError(" | ".join(errors))
    mm.history_start = min(start, mm.history_start or start)
    mm.history_until = max(until, mm.history_until or until)
    mm.source = source
    mm.error = None
    mm.updated_at = datetime.utcnow()
    return source


def resolve_alternative(db: Session, symbol: str) -> str | None:
    """Yahoo nie zna symbolu (np. XTB „AMZN.DE”, a w Yahoo Amazon na Xetrze to „AMZ.DE”).
    Szukamy po ISIN / nazwie na tym samym rynku, sprawdzamy notowanie i walutę, podmieniamy symbol w instrumencie."""
    insts = db.scalars(select(Instrument).where(Instrument.yahoo_symbol == symbol)).all()
    if not insts or not yahoo().available():
        return None
    inst = insts[0]
    base, _, suf = symbol.upper().rpartition(".")
    same_market = {"DE": (".DE", ".F", ".SG", ".MU", ".BE", ".DU"), "F": (".DE", ".F")}.get(suf, (f".{suf}",) if base else ())
    cands: list[str] = []
    if suf == "DE":
        cands.append(f"{base}.F")
    for q in [x for x in (inst.isin, inst.name) if x]:
        try:
            hits = yahoo().search(q)
        except Exception:  # noqa: BLE001
            continue
        for h in hits:
            sym_h = (h.get("symbol") or "").upper()
            if sym_h and (not same_market or sym_h.endswith(same_market)) and (h.get("type") or "EQUITY") in ("EQUITY", "ETF", "MUTUALFUND"):
                cands.append(h["symbol"])
    seen = set()
    for c in cands:
        if c.upper() == symbol.upper() or c in seen:
            continue
        seen.add(c)
        try:
            data = yahoo().chart(c, range_="5d")
        except Exception:  # noqa: BLE001
            continue
        ccy, _ = normalize_currency(data["meta"].get("currency"))
        if inst.currency and ccy and ccy != inst.currency:
            continue
        if not data["closes"]:
            continue
        for i in insts:
            i.yahoo_symbol = c
        old = db.get(MarketMeta, symbol)
        if old is not None:
            db.delete(old)
        log.info("Symbol %s nieznany w Yahoo – dopasowano %s (%s)", symbol, c, inst.name)
        return c
    return None


def _cross_fx_via_usd(db: Session, symbol: str, start: date):
    """XXXPLN=X niedostępne → XXXPLN = USDPLN / USDXXX (symbol Yahoo 'XXX=X' to USD→XXX)."""
    ccy = symbol[:3]
    usdpln = yahoo().chart("USDPLN=X", start=start)["closes"]
    usdxxx = yahoo().chart(f"{ccy}=X", start=start)["closes"]
    closes = {d: usdpln[d] / v for d, v in usdxxx.items() if d in usdpln and v}
    if not closes:
        raise SourceError(f"Brak kursu {ccy}/PLN")
    mm = _meta(db, symbol)
    mm.currency, mm.price_divisor = "PLN", 1.0
    _store_closes(db, symbol, closes, 1.0)


def _previous_close_from_history(db: Session, symbol: str, before: date) -> float | None:
    row = db.execute(select(PriceHistory.close).where(PriceHistory.symbol == symbol, PriceHistory.date < before)
                     .order_by(PriceHistory.date.desc()).limit(1)).first()
    return row[0] if row else None


def apply_quotes(db: Session, quotes: dict[str, dict], source: str, now: datetime):
    for sym, q in quotes.items():
        mm = _meta(db, sym)
        if q.get("currency"):
            ccy, divisor = normalize_currency(q["currency"])
            mm.currency, mm.price_divisor = ccy, divisor
        div = mm.price_divisor or 1.0
        ex = markets.exchange_for(sym)
        qt = q.get("time") or now
        local_day = qt.astimezone(ZoneInfo(ex.tz)).date()
        prev = q.get("previous_close")
        mm.last_price = q["price"] / div
        mm.previous_close = (prev / div) if prev else _previous_close_from_history(db, sym, local_day)
        mm.last_time = _naive(qt)
        mm.quote_checked_at = _naive(now)
        mm.source = source
        mm.error = None
        mm.updated_at = datetime.utcnow()
        if not mm.name and q.get("name"):
            mm.name = q["name"]
        if not mm.instrument_type and q.get("type"):
            mm.instrument_type = q["type"]
        # dzień wolny: sesja trwa od dawna, a kurs wciąż z poprzedniego dnia
        if ex.code not in ("FX", "UNKNOWN") and markets.is_open(ex, now, with_buffer=False):
            since = markets.session_open_since(ex, now)
            today_local = now.astimezone(ZoneInfo(ex.tz)).date()
            if since and since > markets.HOLIDAY_GRACE and local_day < today_local:
                markets.mark_closed_today(ex.code, today_local)


# ---------------------------------------------------------------- cykl odświeżania


def run_cycle(db: Session, force: bool = False, extra: tuple[str, ...] = ()) -> dict:
    """Jeden cykl: plan → brakująca historia → bieżące kursy (zbiorczo). `force` = kursy wszystkich śledzonych."""
    if config.MARKET_DATA_PROVIDER == "offline":
        return {"skipped": "offline"}
    if not _refresh_lock.acquire(blocking=False):
        return {"skipped": "w toku"}
    now = datetime.now(timezone.utc)
    y0, s0 = counter.yahoo, counter.stooq
    errors: dict[str, str] = {}
    try:
        plan = build_plan(db, now, force=force, extra=extra)
        replaced: dict[str, str] = {}
        for sym, (start, until) in plan.history.items():
            reason = plan.tracked.get(sym, "")
            try:
                fetch_history(db, sym, start, until)
                db.commit()
                continue
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                msg = str(exc)[:300]
            if "nieznany symbol" in msg and not sym.endswith("=X") and not sym.startswith("^"):
                try:
                    alt = resolve_alternative(db, sym)
                    if alt:
                        fetch_history(db, alt, start, until)
                        db.commit()
                        replaced[sym] = alt
                        continue
                except Exception as exc2:  # noqa: BLE001
                    db.rollback()
                    msg += f" | dopasowanie: {exc2}"[:200]
            if reason.startswith("historia"):
                # pozycja zamknięta: jedna próba – nie ponawiamy i nie zgłaszamy błędu (wycena po cenach transakcji)
                mm = _meta(db, sym)
                mm.history_start, mm.history_until = start, until
                mm.source, mm.error = "brak", None
                mm.updated_at = datetime.utcnow()
                db.commit()
                continue
            errors[sym] = msg
        if replaced:
            plan.quotes = [replaced.get(q, q) for q in plan.quotes]
        got: dict[str, dict] = {}
        if plan.quotes and yahoo().available():
            try:
                got = yahoo().quotes(plan.quotes)
                apply_quotes(db, got, "yahoo", now)
                db.commit()
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                got = {}
                log.warning("Yahoo – kursy zbiorcze nie powiodły się: %s", exc)
                errors["(kursy Yahoo)"] = str(exc)[:300]
        missing = [s for s in plan.quotes if s not in got]
        if missing and stooq().available():
            try:
                sq = stooq().quotes(missing)
                apply_quotes(db, sq, "stooq", now)
                db.commit()
                got.update(sq)
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                errors["(kursy Stooq)"] = str(exc)[:300]
        # waluty bez własnej pary w Yahoo (np. TWD/PLN): bieżący kurs krzyżowy przez USD
        for sym in [q for q in plan.quotes if q not in got and q.endswith("=X")]:
            mm = db.get(MarketMeta, sym)
            if mm is None or mm.source != "cross" or not yahoo().available():
                continue
            try:
                _cross_fx_via_usd(db, sym, date.today() - timedelta(days=7))
                last = db.execute(select(PriceHistory.date, PriceHistory.close).where(PriceHistory.symbol == sym)
                                  .order_by(PriceHistory.date.desc()).limit(2)).all()
                if last:
                    mm.last_price, mm.last_time = last[0][1], datetime.utcnow()
                    mm.previous_close = last[1][1] if len(last) > 1 else None
                    mm.quote_checked_at, mm.error = _naive(now), None
                    got[sym] = {"price": last[0][1]}
                db.commit()
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                errors[sym] = f"Kurs krzyżowy: {exc}"[:300]
        qinfo = getattr(yahoo(), "last_quote_info", {}) or {}
        for sym in plan.quotes:
            if sym not in got and sym not in errors:
                why = (qinfo.get("failed") or {}).get(sym)
                errors[sym] = "Brak bieżącego kursu" + (f" – Yahoo: {why}" if why else " (Yahoo i Stooq nie zwróciły notowania)")
        for sym, msg in errors.items():
            if not sym.startswith("("):
                mm = _meta(db, sym)
                mm.error = msg[:500]
                mm.updated_at = datetime.utcnow()
        sync_instruments_from_meta(db)
        stats = {
            "at": now.isoformat(), "tracked": len(plan.tracked), "history_fetched": len(plan.history),
            "quotes_requested": len(plan.quotes), "quotes_updated": len(got),
            "skipped_closed_market": len(plan.closed_markets), "yahoo_requests": counter.yahoo - y0,
            "stooq_requests": counter.stooq - s0, "errors": len(errors), "replaced_symbols": replaced,
            "quote_method": ", ".join(qinfo.get("method") or []) or None,
            "batch_status": (qinfo.get("batch_status") or [])[:6],
            "yahoo_blocked_until": yahoo().blocked_until.isoformat() if yahoo().blocked_until else None,
        }
        from .settings import set_setting

        set_setting(db, "last_refresh", datetime.utcnow().isoformat())
        set_setting(db, "market_stats", stats)
        db.commit()
    finally:
        _refresh_lock.release()
    return {"ok": len(got), **stats, "error_details": errors}


def refresh_all(db: Session) -> dict:
    """Przycisk „Odśwież teraz”: kursy wszystkich śledzonych symboli (historia nadal tylko brakująca)."""
    return run_cycle(db, force=True)


def check_symbol(db: Session, symbol: str) -> dict:
    """Weryfikacja symbolu z widoku Instrumenty (jedno zapytanie)."""
    data = yahoo().chart(symbol, range_="5d")
    q = quote_from_meta(data["meta"], data["closes"])
    if not q:
        raise SourceError("Brak notowania")
    ccy, divisor = normalize_currency(q.get("currency"))
    return {"currency": ccy, "price": q["price"] / divisor, "name": q.get("name"), "type": q.get("type")}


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
        # LSE notuje w USD/GBP/GBX – waluta linii notowania z Yahoo jest rozstrzygająca
        if inst.yahoo_symbol.endswith(".L") and m.currency and m.currency != inst.currency and inst.asset_type != "CFD":
            log.info("Waluta %s: %s → %s (wg Yahoo)", inst.symbol, inst.currency, m.currency)
            inst.currency = m.currency
    db.commit()


def _run_async(**kwargs):
    from ..db import SessionLocal

    def run():
        s = SessionLocal()
        try:
            run_cycle(s, **kwargs)
        except Exception:  # noqa: BLE001
            log.exception("Odświeżanie danych rynkowych nie powiodło się")
        finally:
            s.close()

    threading.Thread(target=run, daemon=True).start()


def maybe_refresh_async():
    """Przy wejściu na stronę: cykl w tle, jeśli ostatni był dawniej niż QUOTE_REFRESH_MINUTES temu."""
    from ..db import SessionLocal
    from .settings import get_setting

    db = SessionLocal()
    try:
        last = get_setting(db, "last_refresh")
    finally:
        db.close()
    if last and datetime.utcnow() - datetime.fromisoformat(last) < timedelta(minutes=config.QUOTE_REFRESH_MINUTES):
        return
    _run_async()


def ensure_symbols_async(db: Session, symbols: list[str]):
    """Benchmark wybrany w Analizie, którego jeszcze nie mamy – dociągamy historię w tle."""
    have = {m.symbol for m in db.scalars(select(MarketMeta).where(MarketMeta.history_start.is_not(None)))}
    missing = tuple(s for s in symbols if s not in have)
    if missing and config.MARKET_DATA_PROVIDER != "offline":
        _run_async(extra=missing)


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

    def _to_pivot(self, ccy: str, _depth: int = 0) -> pd.Series:
        if ccy == PIVOT:
            return pd.Series(dtype=float)
        s = self._raw(fx_symbol(ccy)).copy()
        meta = self._meta.get(fx_symbol(ccy))
        if meta and meta.last_price and not s.empty:
            s.loc[pd.Timestamp(date.today())] = meta.last_price
        if s.empty and _depth == 0:
            s = self._derived_to_pivot(ccy)
        return s

    def _derived_to_pivot(self, ccy: str) -> pd.Series:
        """Brak notowań waluty → kurs z własnych przewalutowań (np. USD↔TWD w IBKR) × kurs drugiej waluty do PLN."""
        groups: dict[str, list[Transaction]] = defaultdict(list)
        for t in self.db.scalars(select(Transaction).where(Transaction.type == TxType.FX, Transaction.group_id.is_not(None))):
            groups[t.group_id].append(t)
        pts: dict[pd.Timestamp, float] = {}
        for legs in groups.values():
            mine = [t for t in legs if t.currency == ccy and t.amount]
            other = [t for t in legs if t.currency != ccy and t.amount]
            if len(mine) != 1 or len(other) != 1 or mine[0].amount * other[0].amount >= 0:
                continue
            o = other[0]
            rate = -o.amount / mine[0].amount  # 1 ccy = rate × waluta o
            if o.currency == PIVOT:
                pts[pd.Timestamp(o.date)] = rate
            else:
                ps = self._to_pivot(o.currency, _depth=1)
                if ps.empty:
                    continue
                ps = ps.sort_index()
                prior = ps[ps.index <= pd.Timestamp(o.date)]
                pts[pd.Timestamp(o.date)] = rate * float((prior if len(prior) else ps).iloc[-1 if len(prior) else 0])
        # transakcje na instrumentach w tej walucie rozliczone w innej walucie konta:
        # |kwota| / (ilość × cena) = kurs waluty instrumentu do waluty konta (z prowizją – błąd rzędu ułamka %)
        if not pts:
            inst_ids = [i.id for i in self.instruments.values() if i.currency == ccy]
            if inst_ids:
                q = select(Transaction).where(Transaction.instrument_id.in_(inst_ids),
                                              Transaction.type.in_([TxType.BUY, TxType.SELL]))
                for t in self.db.scalars(q):
                    if t.currency == ccy or not t.quantity or not t.price or not t.amount:
                        continue
                    mult = self.instruments[t.instrument_id].multiplier or 1.0
                    rate = abs(t.amount) / (abs(t.quantity) * t.price * mult)
                    if t.currency == PIVOT:
                        pts[pd.Timestamp(t.date)] = rate
                        continue
                    ps = self._to_pivot(t.currency, _depth=1)
                    if ps.empty:
                        continue
                    ps = ps.sort_index()
                    prior = ps[ps.index <= pd.Timestamp(t.date)]
                    pts[pd.Timestamp(t.date)] = rate * float((prior if len(prior) else ps).iloc[-1 if len(prior) else 0])
        if pts:
            log.warning("Brak notowań %s/PLN – kurs wyliczony z własnych transakcji (%d pkt)", ccy, len(pts))
        return pd.Series(pts, dtype=float).sort_index()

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

    def price_status(self, instrument_id: int) -> str:
        """'rynek' | 'nieaktualna' (ostatnie notowanie > 7 dni) | 'ręczna' | 'transakcja' (brak notowań)."""
        inst = self.instruments[instrument_id]
        s = self._raw(inst.yahoo_symbol) if inst.yahoo_symbol else pd.Series(dtype=float)
        meta = self._meta.get(inst.yahoo_symbol) if inst.yahoo_symbol else None
        last = max([x for x in [s.index.max() if not s.empty else None,
                                pd.Timestamp(meta.last_time.date()) if meta and meta.last_time else None] if x is not None],
                   default=None)
        if last is None:
            return "ręczna" if inst.manual_price is not None else "transakcja"
        return "rynek" if (pd.Timestamp(date.today()) - last).days <= 7 else "nieaktualna"

    def series_for_symbol(self, symbol: str) -> tuple[pd.Series, str | None]:
        """Seria benchmarku (cena zamknięcia skorygowana o splity – do porównań wystarcza)."""
        meta = self._meta.get(symbol)
        s = self._raw(symbol).copy()
        if meta and meta.last_price and not s.empty:
            s.loc[pd.Timestamp(date.today())] = meta.last_price
        return s, meta.currency if meta else None
