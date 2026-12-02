"""Klienty źródeł danych rynkowych: Yahoo Finance (główne) i Stooq (zapasowe).

Yahoo nie ma oficjalnego API – korzystamy z endpointów używanych przez stronę finance.yahoo.com. Żeby nie być
odrzucanym (HTTP 429) z serwerów w chmurze:
  * zapytania wysyłamy przez curl_cffi z odciskiem TLS/HTTP2 przeglądarki Chrome (zwykły klient Pythona jest
    rozpoznawany po samym nawiązaniu połączenia),
  * najpierw pobieramy ciasteczko sesji i token „crumb” – tak jak przeglądarka,
  * bieżące kursy pobieramy zbiorczo (wiele symboli w jednym zapytaniu),
  * przy 429 ponawiamy z odczekaniem, a po powtarzających się odmowach robimy przerwę (circuit breaker).
"""
from __future__ import annotations

import csv
import io
import logging
import time as _time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .. import config

log = logging.getLogger(__name__)

try:  # curl_cffi: odcisk przeglądarki; bez niego (np. w testach) zwykły httpx
    from curl_cffi import requests as _creq
except Exception:  # noqa: BLE001
    _creq = None
import httpx


class RateLimited(Exception):
    """Źródło odmówiło (429 / limit dzienny)."""


class SourceError(Exception):
    pass


class Counter:
    """Licznik zapytań HTTP – pokazywany w Ustawieniach, żeby było widać, ile naprawdę pytamy."""

    def __init__(self):
        self.yahoo = 0
        self.stooq = 0


counter = Counter()

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


class _Http:
    def __init__(self):
        if _creq is not None:
            self.s = _creq.Session(impersonate="chrome")
            self.kind = "curl_cffi"
        else:
            self.s = httpx.Client(headers={"User-Agent": UA}, timeout=20.0, follow_redirects=True)
            self.kind = "httpx"

    def get(self, url: str, params: dict | None = None):
        if self.kind == "curl_cffi":
            return self.s.get(url, params=params, timeout=20, allow_redirects=True)
        return self.s.get(url, params=params)


# ---------------------------------------------------------------- Yahoo


class YahooClient:
    Q1 = "https://query1.finance.yahoo.com"
    Q2 = "https://query2.finance.yahoo.com"
    BATCH = 40

    def __init__(self, http: _Http | None = None, sleep=_time.sleep):
        self.http = http or _Http()
        self.sleep = sleep
        self.crumb: str | None = None
        self._crumb_tried_at: float = 0.0
        self.blocked_until: datetime | None = None
        self._consecutive_429 = 0
        self._batch_off_until: datetime | None = None
        self.last_quote_info: dict = {}

    # --- infrastruktura
    def available(self) -> bool:
        return not (self.blocked_until and datetime.now(timezone.utc) < self.blocked_until)

    def _get(self, url: str, params: dict | None = None, retries: int = 2):
        if not self.available():
            raise RateLimited(f"Yahoo wstrzymane do {self.blocked_until:%H:%M} UTC po odmowach 429")
        delay = 2.0
        for attempt in range(retries + 1):
            counter.yahoo += 1
            r = self.http.get(url, params)
            if r.status_code != 429:
                self._consecutive_429 = 0
                return r
            self._consecutive_429 += 1
            if attempt < retries:
                self.sleep(delay)
                delay *= 2.5
        if self._consecutive_429 >= 3:
            self.blocked_until = datetime.now(timezone.utc) + timedelta(minutes=30)
            log.warning("Yahoo: seria odmów 429 – przerwa do %s", self.blocked_until)
        raise RateLimited("Yahoo: 429 Too Many Requests")

    def _ensure_crumb(self) -> str | None:
        if self.crumb:
            return self.crumb
        if _time.time() - self._crumb_tried_at < 600:
            return None
        self._crumb_tried_at = _time.time()
        try:
            counter.yahoo += 1
            self.http.get("https://fc.yahoo.com")  # ustawia ciasteczko sesji (odpowiedź 404 jest normalna)
            r = self._get(f"{self.Q1}/v1/test/getcrumb", retries=0)
            text = (r.text or "").strip()
            if r.status_code == 200 and text and "<" not in text and len(text) < 50:
                self.crumb = text
        except RateLimited:
            raise
        except Exception as exc:  # noqa: BLE001
            log.info("Yahoo: brak tokenu crumb (%s) – zapytania zbiorcze przez spark", exc)
        return self.crumb

    # --- historia (jedno zapytanie na symbol, tylko gdy brakuje dni)
    def chart(self, symbol: str, start: date | None = None, range_: str | None = None) -> dict:
        params = {"interval": "1d", "events": "split", "includePrePost": "false"}
        if range_:
            params["range"] = range_
        else:
            params["period1"] = int(datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc).timestamp())
            params["period2"] = int(datetime.now(timezone.utc).timestamp()) + 86400
        r = self._get(f"{self.Q2}/v8/finance/chart/{symbol}", params)
        if r.status_code == 404:
            raise SourceError(f"Yahoo: nieznany symbol {symbol}")
        if r.status_code >= 400:
            raise SourceError(f"Yahoo: HTTP {r.status_code} dla {symbol}")
        return parse_chart(r.json())

    # --- bieżące kursy: zbiorczo
    def quotes(self, symbols: list[str]) -> dict[str, dict]:
        """Bieżące kursy. Najpierw zbiorczo (v7/quote, spark); czego nie ma – z endpointu wykresu (1 zapytanie/symbol).

        Jeśli zapytania zbiorcze nic nie zwracają (Yahoo potrafi je blokować dla serwerów), wyłączamy je na 6 h.
        Przebieg zapisujemy w `last_quote_info` (widoczne w Ustawieniach)."""
        info = {"method": [], "batch_status": [], "failed": {}}
        self.last_quote_info = info
        out: dict[str, dict] = {}
        now = datetime.now(timezone.utc)
        if symbols and not (self._batch_off_until and now < self._batch_off_until):
            try:
                out.update(self._batch_quotes(symbols, info))
            except RateLimited:
                raise
            except Exception as exc:  # noqa: BLE001
                info["batch_status"].append(f"błąd: {exc}"[:200])
            if out:
                info["method"].append("zbiorczo")
            else:
                self._batch_off_until = now + timedelta(hours=6)
                info["batch_status"].append("brak wyników – zapytania zbiorcze wyłączone na 6 h")
        missing = [s for s in symbols if s not in out]
        for sym in missing:
            try:
                data = self.chart(sym, range_="5d")
                q = quote_from_meta(data["meta"], data["closes"])
                if q:
                    out[sym] = q
                else:
                    info["failed"][sym] = "wykres bez bieżącej ceny"
            except RateLimited as exc:
                info["failed"][sym] = str(exc)
                break  # nie dobijamy Yahoo; to, co mamy, zostaje
            except Exception as exc:  # noqa: BLE001
                info["failed"][sym] = str(exc)[:200]
        if missing:
            info["method"].append(f"wykres ({len(missing)} symboli)")
        return out

    def _batch_quotes(self, symbols: list[str], info: dict) -> dict[str, dict]:
        got_all: dict[str, dict] = {}
        crumb = self._ensure_crumb()
        if not crumb:
            info["batch_status"].append("brak tokenu crumb – pomijam v7/quote")
        for i in range(0, len(symbols), self.BATCH):
            chunk = symbols[i:i + self.BATCH]
            got: dict[str, dict] = {}
            if crumb:
                r = self._get(f"{self.Q1}/v7/finance/quote", {"symbols": ",".join(chunk), "crumb": crumb})
                info["batch_status"].append(f"v7/quote HTTP {r.status_code}")
                if r.status_code == 401:
                    self.crumb = None
                elif r.status_code < 400:
                    got = parse_quote(r.json())
            missing = [s for s in chunk if s not in got]
            for j in range(0, len(missing), 20):  # spark: do 20 symboli w zapytaniu, bez tokenu
                part = missing[j:j + 20]
                r = self._get(f"{self.Q1}/v7/finance/spark", {"symbols": ",".join(part), "range": "5d", "interval": "1d"})
                info["batch_status"].append(f"spark HTTP {r.status_code}")
                if r.status_code < 400:
                    try:
                        got.update(parse_spark(r.json()))
                    except Exception as exc:  # noqa: BLE001
                        info["batch_status"].append(f"spark: nieczytelna odpowiedź ({exc})"[:120])
            got_all.update(got)
        return got_all

    def search(self, query: str) -> list[dict]:
        r = self._get(f"{self.Q2}/v1/finance/search", {"q": query, "quotesCount": 8, "newsCount": 0})
        r.raise_for_status() if hasattr(r, "raise_for_status") else None
        return [
            {"symbol": q.get("symbol"), "name": q.get("longname") or q.get("shortname"),
             "exchange": q.get("exchDisp") or q.get("exchange"), "type": q.get("quoteType")}
            for q in r.json().get("quotes", []) if q.get("symbol")
        ]


def _ts_to_date(ts: int, offset: int) -> date:
    return datetime.fromtimestamp(ts + (offset or 0), tz=timezone.utc).date()


def parse_chart(payload: dict) -> dict:
    data = payload.get("chart", {})
    if data.get("error"):
        raise SourceError(data["error"].get("description") or str(data["error"]))
    res = (data.get("result") or [None])[0]
    if not res:
        raise SourceError("Yahoo: pusta odpowiedź")
    meta = res.get("meta", {})
    off = meta.get("gmtoffset", 0) or 0
    closes: dict[date, float] = {}
    quote = (res.get("indicators", {}).get("quote") or [{}])[0]
    for t, c in zip(res.get("timestamp") or [], quote.get("close") or []):
        if c is not None:
            closes[_ts_to_date(t, off)] = float(c)
    splits = []
    for ev in (res.get("events", {}).get("splits") or {}).values():
        num, den = ev.get("numerator") or 0, ev.get("denominator") or 0
        if num and den:
            splits.append((_ts_to_date(ev["date"], off), float(num) / float(den)))
    return {"meta": meta, "closes": closes, "splits": splits}


def quote_from_meta(meta: dict, closes: dict[date, float] | None = None) -> dict | None:
    """Wspólny format kursu: price, previous_close, time (UTC), currency, name, type."""
    price = meta.get("regularMarketPrice")
    if price is None:
        return None
    mt = meta.get("regularMarketTime")
    prev = meta.get("regularMarketPreviousClose") or meta.get("previousClose")
    if closes and mt:
        last_day = _ts_to_date(mt, meta.get("gmtoffset") or 0)
        earlier = [c for d, c in sorted(closes.items()) if d < last_day]
        if earlier:
            prev = earlier[-1]
    prev = prev or meta.get("chartPreviousClose")
    return {
        "price": float(price),
        "previous_close": float(prev) if prev else None,
        "time": datetime.fromtimestamp(mt, tz=timezone.utc) if mt else None,
        "currency": meta.get("currency"),
        "name": meta.get("longName") or meta.get("shortName"),
        "type": meta.get("quoteType") or meta.get("instrumentType"),
        "market_state": meta.get("marketState"),
    }


def parse_quote(payload: dict) -> dict[str, dict]:
    out = {}
    for q in payload.get("quoteResponse", {}).get("result", []) or []:
        sym = q.get("symbol")
        parsed = quote_from_meta(q) if sym else None
        if parsed:
            out[sym] = parsed
    return out


def parse_spark(payload: dict) -> dict[str, dict]:
    """Obsługuje oba spotykane kształty odpowiedzi spark."""
    out = {}
    if "spark" in payload:
        for item in payload["spark"].get("result", []) or []:
            sym = item.get("symbol")
            for resp in item.get("response", []) or []:
                try:
                    ch = parse_chart({"chart": {"result": [resp]}})
                except SourceError:
                    continue
                q = quote_from_meta(ch["meta"], ch["closes"])
                if sym and q:
                    out[sym] = q
        return out
    for sym, item in payload.items():
        if not isinstance(item, dict):
            continue
        closes_list = [c for c in (item.get("close") or []) if c is not None]
        if not closes_list:
            continue
        ts = item.get("timestamp") or []
        out[sym] = {
            "price": float(closes_list[-1]),
            "previous_close": float(closes_list[-2]) if len(closes_list) > 1 else item.get("chartPreviousClose"),
            "time": datetime.fromtimestamp(ts[-1], tz=timezone.utc) if ts else None,
            "currency": None, "name": None, "type": None, "market_state": None,
        }
    return out


# ---------------------------------------------------------------- Stooq (zapasowe)

STOOQ_INDEX = {
    "^GSPC": "^spx", "^NDX": "^ndx", "^DJI": "^dji", "^IXIC": "^ndq", "^GDAXI": "^dax", "^FTSE": "^ukx",
    "^FCHI": "^cac", "^N225": "^nkx", "^HSI": "^hsi", "^TWII": "^twse", "000001.SS": "^shc", "^STOXX50E": "^stx",
}
STOOQ_SUFFIX = {"": ".us", "WA": "", "DE": ".de", "F": ".de", "T": ".jp", "HK": ".hk", "BD": ".hu"}


def to_stooq(symbol: str) -> str | None:
    """Symbol Yahoo → Stooq. None, gdy Stooq nie ma rynku lub przeliczenie byłoby niepewne (np. pensy na LSE)."""
    s = symbol.upper()
    if s in STOOQ_INDEX:
        return STOOQ_INDEX[s]
    if s.endswith("=X"):
        pair = s[:-2]
        return pair.lower() if len(pair) == 6 else None
    if s.startswith("^"):
        return None
    base, suf = (s.rsplit(".", 1) + [""])[:2] if "." in s else (s, "")
    if suf not in STOOQ_SUFFIX:
        return None
    if suf == "HK":
        base = base.lstrip("0")
    return base.lower().replace("-", ".") + STOOQ_SUFFIX[suf]


class StooqClient:
    BASE = "https://stooq.com"

    def __init__(self, http: _Http | None = None):
        self.http = http or _Http()
        self.blocked_until: datetime | None = None

    def available(self) -> bool:
        return not (self.blocked_until and datetime.now(timezone.utc) < self.blocked_until)

    def _get_csv(self, path: str, params: dict) -> list[list[str]]:
        if not self.available():
            raise RateLimited("Stooq: przerwa po przekroczeniu limitu")
        if config.STOOQ_API_KEY:
            params = {**params, "apikey": config.STOOQ_API_KEY}
        counter.stooq += 1
        r = self.http.get(f"{self.BASE}{path}", params)
        text = r.text or ""
        low = text[:300].lower()
        if r.status_code == 429 or "exceeded" in low or "przekroczon" in low:
            self.blocked_until = datetime.now(timezone.utc) + timedelta(hours=3)
            raise RateLimited("Stooq: przekroczony dzienny limit zapytań")
        if r.status_code >= 400 or text.lstrip().startswith("<"):
            hint = "" if config.STOOQ_API_KEY else " (Stooq wymaga klucza API – ustaw STOOQ_API_KEY)"
            raise SourceError(f"Stooq: odpowiedź nie jest plikiem CSV{hint}")
        return [row for row in csv.reader(io.StringIO(text)) if row]

    def daily(self, symbol: str, start: date) -> dict[date, float]:
        sq = to_stooq(symbol)
        if not sq:
            raise SourceError(f"Stooq: brak odpowiednika dla {symbol}")
        rows = self._get_csv("/q/d/l/", {"s": sq, "i": "d", "d1": start.strftime("%Y%m%d"),
                                         "d2": date.today().strftime("%Y%m%d")})
        out = {}
        for row in rows[1:]:
            try:
                out[datetime.strptime(row[0], "%Y-%m-%d").date()] = float(row[4])
            except (ValueError, IndexError):
                continue
        if not out:
            raise SourceError(f"Stooq: brak danych dla {sq}")
        return out

    def quotes(self, symbols: list[str]) -> dict[str, dict]:
        mapping = {to_stooq(s): s for s in symbols if to_stooq(s)}
        if not mapping:
            return {}
        rows = self._get_csv("/q/l/", {"s": " ".join(mapping), "f": "sd2t2c", "h": "", "e": "csv"})
        out = {}
        for row in rows[1:]:
            if len(row) < 4 or row[3] in ("N/D", ""):
                continue
            ysym = mapping.get(row[0].lower())
            try:
                t = datetime.strptime(f"{row[1]} {row[2]}", "%Y-%m-%d %H:%M:%S").replace(
                    tzinfo=ZoneInfo("Europe/Warsaw")).astimezone(timezone.utc)  # Stooq podaje czas polski
                out[ysym] = {"price": float(row[3]), "previous_close": None, "time": t, "currency": None,
                             "name": None, "type": None, "market_state": None}
            except ValueError:
                continue
        return out


_yahoo: YahooClient | None = None
_stooq: StooqClient | None = None


def yahoo() -> YahooClient:
    global _yahoo
    if _yahoo is None:
        _yahoo = YahooClient()
    return _yahoo


def stooq() -> StooqClient:
    global _stooq
    if _stooq is None:
        _stooq = StooqClient()
    return _stooq
