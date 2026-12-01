"""Godziny sesji giełd – decydują, kiedy w ogóle pytamy o notowania.

Godziny podane w czasie lokalnym giełdy (strefa IANA, więc zmiany czasu letniego są uwzględniane automatycznie).
Koniec sesji obejmuje fixing/aukcję zamknięcia. Źródła i data weryfikacji: docs/requirements.md (sekcja 3).

Święta giełdowe nie są zapisane na sztywno: jeśli w godzinach sesji notowanie nie zmienia daty na dzisiejszą,
giełda jest oznaczana jako zamknięta do końca dnia (patrz `mark_closed_today`).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

CLOSE_BUFFER = timedelta(minutes=20)  # po zamknięciu jeszcze ok. 20 min, żeby złapać kurs zamknięcia
HOLIDAY_GRACE = timedelta(minutes=45)  # po tylu minutach sesji brak dzisiejszego notowania = dzień wolny


@dataclass(frozen=True)
class Exchange:
    code: str
    name: str
    tz: str
    sessions: tuple[tuple[time, time], ...]  # sesje w ciągu dnia (np. przerwa obiadowa w Azji)
    weekdays: tuple[int, ...] = (0, 1, 2, 3, 4)


def _t(h: int, m: int = 0) -> time:
    return time(h, m)


EXCHANGES: dict[str, Exchange] = {e.code: e for e in [
    Exchange("US", "NYSE / Nasdaq", "America/New_York", ((_t(9, 30), _t(16, 0)),)),
    Exchange("TSX", "Toronto", "America/Toronto", ((_t(9, 30), _t(16, 0)),)),
    Exchange("GPW", "GPW Warszawa", "Europe/Warsaw", ((_t(9, 0), _t(17, 5)),)),
    Exchange("XETRA", "Xetra", "Europe/Berlin", ((_t(9, 0), _t(17, 35)),)),
    Exchange("DE_REGIONAL", "Frankfurt / Stuttgart / gettex", "Europe/Berlin", ((_t(8, 0), _t(22, 0)),)),
    Exchange("LSE", "London Stock Exchange", "Europe/London", ((_t(8, 0), _t(16, 35)),)),
    Exchange("EURONEXT", "Euronext (Paryż, Amsterdam, Bruksela, Lizbona)", "Europe/Paris", ((_t(9, 0), _t(17, 35)),)),
    Exchange("DUBLIN", "Euronext Dublin", "Europe/Dublin", ((_t(8, 0), _t(16, 35)),)),
    Exchange("MILAN", "Borsa Italiana", "Europe/Rome", ((_t(9, 0), _t(17, 35)),)),
    Exchange("MADRID", "BME Madryt", "Europe/Madrid", ((_t(9, 0), _t(17, 35)),)),
    Exchange("SIX", "SIX Zurych", "Europe/Zurich", ((_t(9, 0), _t(17, 35)),)),
    Exchange("STOCKHOLM", "Nasdaq Sztokholm", "Europe/Stockholm", ((_t(9, 0), _t(17, 30)),)),
    Exchange("COPENHAGEN", "Nasdaq Kopenhaga", "Europe/Copenhagen", ((_t(9, 0), _t(17, 0)),)),
    Exchange("HELSINKI", "Nasdaq Helsinki", "Europe/Helsinki", ((_t(10, 0), _t(18, 30)),)),
    Exchange("OSLO", "Oslo Børs", "Europe/Oslo", ((_t(9, 0), _t(16, 25)),)),
    Exchange("VIENNA", "Wiener Börse", "Europe/Vienna", ((_t(9, 0), _t(17, 35)),)),
    Exchange("PRAGUE", "Giełda praska", "Europe/Prague", ((_t(9, 0), _t(16, 25)),)),
    Exchange("BUDAPEST", "Giełda budapeszteńska", "Europe/Budapest", ((_t(9, 0), _t(17, 5)),)),
    Exchange("TWSE", "Tajwan (TWSE / TPEx)", "Asia/Taipei", ((_t(9, 0), _t(13, 30)),)),
    Exchange("CHINA", "Szanghaj / Shenzhen", "Asia/Shanghai", ((_t(9, 30), _t(11, 30)), (_t(13, 0), _t(15, 0)))),
    Exchange("HKEX", "Hongkong", "Asia/Hong_Kong", ((_t(9, 30), _t(12, 0)), (_t(13, 0), _t(16, 10)))),
    Exchange("TOKYO", "Tokio (TSE)", "Asia/Tokyo", ((_t(9, 0), _t(11, 30)), (_t(12, 30), _t(15, 30)))),
    Exchange("ASX", "Sydney (ASX)", "Australia/Sydney", ((_t(10, 0), _t(16, 12)),)),
    # Forex: handel ciągły od niedzieli 17:00 do piątku 17:00 czasu nowojorskiego
    Exchange("FX", "Rynek walutowy", "America/New_York", ((_t(0, 0), _t(23, 59)),), (0, 1, 2, 3, 4, 6)),
    # nieznany rynek: pytamy w dni robocze przez całą dobę (bezpieczne, choć mniej oszczędne)
    Exchange("UNKNOWN", "Nieznany rynek", "UTC", ((_t(0, 0), _t(23, 59)),)),
]}

SUFFIX_EXCHANGE = {
    "WA": "GPW", "DE": "XETRA", "F": "DE_REGIONAL", "SG": "DE_REGIONAL", "MU": "DE_REGIONAL", "BE": "DE_REGIONAL",
    "DU": "DE_REGIONAL", "HM": "DE_REGIONAL", "L": "LSE", "IL": "LSE", "PA": "EURONEXT", "AS": "EURONEXT",
    "BR": "EURONEXT", "LS": "EURONEXT", "IR": "DUBLIN", "MI": "MILAN", "MC": "MADRID", "SW": "SIX",
    "ST": "STOCKHOLM", "CO": "COPENHAGEN", "HE": "HELSINKI", "OL": "OSLO", "VI": "VIENNA", "PR": "PRAGUE",
    "BD": "BUDAPEST", "TW": "TWSE", "TWO": "TWSE", "SS": "CHINA", "SZ": "CHINA", "HK": "HKEX", "T": "TOKYO",
    "AX": "ASX", "TO": "TSX", "V": "TSX",
}

INDEX_EXCHANGE = {
    "^GSPC": "US", "^SP500TR": "US", "^NDX": "US", "^IXIC": "US", "^DJI": "US", "^RUT": "US", "^VIX": "US",
    "^STOXX50E": "XETRA", "^STOXX": "XETRA", "^GDAXI": "XETRA", "^FTSE": "LSE", "^FCHI": "EURONEXT",
    "^AEX": "EURONEXT", "^IBEX": "MADRID", "^SSMI": "SIX", "^N225": "TOKYO", "^HSI": "HKEX", "^TWII": "TWSE",
    "^AXJO": "ASX", "^GSPTSE": "TSX",
}


def exchange_for(symbol: str) -> Exchange:
    s = symbol.upper()
    if s.endswith("=X"):
        return EXCHANGES["FX"]
    if s in INDEX_EXCHANGE:
        return EXCHANGES[INDEX_EXCHANGE[s]]
    if "." in s and not s.startswith("^"):
        return EXCHANGES[SUFFIX_EXCHANGE.get(s.rsplit(".", 1)[1], "UNKNOWN")]
    if s.startswith("^"):
        return EXCHANGES["UNKNOWN"]
    return EXCHANGES["US"]  # symbole bez sufiksu to w Yahoo rynek amerykański


# ---------------------------------------------------------------- dni wolne wykryte w trakcie działania

_closed_today: dict[str, date] = {}


def mark_closed_today(code: str, local_day: date):
    _closed_today[code] = local_day


def _is_marked_closed(code: str, local_day: date) -> bool:
    return _closed_today.get(code) == local_day


# ---------------------------------------------------------------- logika godzin


def _local(ex: Exchange, now: datetime) -> datetime:
    return now.astimezone(ZoneInfo(ex.tz))


def _fx_open(now: datetime) -> bool:
    ny = now.astimezone(ZoneInfo("America/New_York"))
    wd, t = ny.weekday(), ny.time()
    if wd == 5:
        return False
    if wd == 6:
        return t >= time(17, 0)
    if wd == 4:
        return t < (datetime.combine(ny.date(), time(17, 0)) + CLOSE_BUFFER).time()
    return True


def is_open(ex: Exchange, now: datetime | None = None, with_buffer: bool = True) -> bool:
    """Czy w tej chwili trwa sesja (z buforem po zamknięciu na kurs zamknięcia)."""
    now = now or datetime.now(timezone.utc)
    if ex.code == "FX":
        return _fx_open(now)
    loc = _local(ex, now)
    if loc.weekday() not in ex.weekdays or _is_marked_closed(ex.code, loc.date()):
        return False
    for start, end in ex.sessions:
        s = datetime.combine(loc.date(), start, tzinfo=loc.tzinfo)
        e = datetime.combine(loc.date(), end, tzinfo=loc.tzinfo) + (CLOSE_BUFFER if with_buffer else timedelta(0))
        if s <= loc <= e:
            return True
    return False


def session_open_since(ex: Exchange, now: datetime) -> timedelta | None:
    """Ile trwa dzisiejsza sesja (od pierwszego otwarcia) – do wykrywania dni wolnych."""
    loc = _local(ex, now)
    first = datetime.combine(loc.date(), ex.sessions[0][0], tzinfo=loc.tzinfo)
    return loc - first if loc >= first else None


def last_close(ex: Exchange, now: datetime | None = None) -> datetime:
    """Moment (UTC) ostatniego zakończonego zamknięcia sesji + bufor. Po nim mamy ostateczny kurs zamknięcia."""
    now = now or datetime.now(timezone.utc)
    if ex.code == "FX":
        ny = now.astimezone(ZoneInfo("America/New_York"))
        d = ny.date()
        for _ in range(8):
            if d.weekday() in (0, 1, 2, 3, 4):
                c = datetime.combine(d, time(17, 0), tzinfo=ny.tzinfo) + CLOSE_BUFFER
                if c <= now:
                    return c.astimezone(timezone.utc)
            d -= timedelta(days=1)
        return now - timedelta(days=7)
    loc = _local(ex, now)
    d = loc.date()
    for _ in range(10):
        if d.weekday() in ex.weekdays:
            c = datetime.combine(d, ex.sessions[-1][1], tzinfo=loc.tzinfo) + CLOSE_BUFFER
            if c <= now:
                return c.astimezone(timezone.utc)
        d -= timedelta(days=1)
    return now - timedelta(days=10)


def last_session_date(ex: Exchange, now: datetime | None = None) -> date:
    """Data (lokalna) ostatniej zakończonej sesji – do niej powinna sięgać historia cen dziennych."""
    lc = last_close(ex, now)
    return lc.astimezone(ZoneInfo(ex.tz)).date()
