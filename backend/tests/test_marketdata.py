from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.services import markets
from app.services.providers import RateLimited, YahooClient, parse_chart, parse_quote, parse_spark, to_stooq

WAW = ZoneInfo("Europe/Warsaw")


def at(y, m, d, h, mi, tz):
    return datetime(y, m, d, h, mi, tzinfo=ZoneInfo(tz)).astimezone(timezone.utc)


# ---------------------------------------------------------------- godziny giełd


@pytest.mark.parametrize("symbol,code", [
    ("AAPL", "US"), ("CDR.WA", "GPW"), ("ASML.AS", "EURONEXT"), ("VUSA.L", "LSE"), ("2330.TW", "TWSE"),
    ("600519.SS", "CHINA"), ("000001.SZ", "CHINA"), ("0700.HK", "HKEX"), ("VWCE.DE", "XETRA"), ("^GSPC", "US"),
    ("^TWII", "TWSE"), ("EURPLN=X", "FX"), ("7203.T", "TOKYO"),
])
def test_exchange_mapping(symbol, code):
    assert markets.exchange_for(symbol).code == code


def test_us_session_respects_new_york_time_and_dst():
    us = markets.EXCHANGES["US"]
    # wtorek 2026-12-01: 9:29 NY zamknięte, 9:30 otwarte, 16:15 jeszcze bufor, 16:25 zamknięte
    assert not markets.is_open(us, at(2026, 12, 1, 9, 29, "America/New_York"))
    assert markets.is_open(us, at(2026, 12, 1, 9, 30, "America/New_York"))
    assert markets.is_open(us, at(2026, 12, 1, 16, 15, "America/New_York"))
    assert not markets.is_open(us, at(2026, 12, 1, 16, 25, "America/New_York"))
    # weekend
    assert not markets.is_open(us, at(2026, 12, 5, 12, 0, "America/New_York"))


def test_gpw_and_china_lunch_break():
    gpw = markets.EXCHANGES["GPW"]
    assert markets.is_open(gpw, at(2026, 12, 1, 16, 59, "Europe/Warsaw"))
    assert not markets.is_open(gpw, at(2026, 12, 1, 8, 30, "Europe/Warsaw"))
    cn = markets.EXCHANGES["CHINA"]
    assert markets.is_open(cn, at(2026, 12, 1, 10, 0, "Asia/Shanghai"))
    assert not markets.is_open(cn, at(2026, 12, 1, 12, 30, "Asia/Shanghai"))  # przerwa obiadowa
    assert markets.is_open(cn, at(2026, 12, 1, 14, 0, "Asia/Shanghai"))


def test_fx_trades_sunday_evening_to_friday():
    fx = markets.EXCHANGES["FX"]
    assert not markets.is_open(fx, at(2026, 12, 5, 12, 0, "America/New_York"))  # sobota
    assert markets.is_open(fx, at(2026, 12, 6, 18, 0, "America/New_York"))  # niedziela wieczór
    assert not markets.is_open(fx, at(2026, 12, 4, 18, 0, "America/New_York"))  # piątek po 17:20


def test_last_close_and_session_date():
    us = markets.EXCHANGES["US"]
    # poniedziałek rano w Polsce → ostatnia zakończona sesja USA to piątek
    now = at(2026, 11, 30, 9, 0, "Europe/Warsaw")
    assert markets.last_session_date(us, now) == date(2026, 11, 27)
    tw = markets.EXCHANGES["TWSE"]
    assert markets.last_session_date(tw, now) == date(2026, 11, 30)  # Tajwan zamknął się o 13:30 lokalnie


def test_holiday_marking():
    gpw = markets.EXCHANGES["GPW"]
    now = at(2026, 12, 24, 11, 0, "Europe/Warsaw")
    assert markets.is_open(gpw, now)
    markets.mark_closed_today("GPW", date(2026, 12, 24))
    assert not markets.is_open(gpw, now)
    markets._closed_today.clear()


# ---------------------------------------------------------------- parsowanie odpowiedzi


CHART = {"chart": {"result": [{
    "meta": {"currency": "USD", "regularMarketPrice": 190.5, "regularMarketTime": 1764709200, "gmtoffset": -18000,
             "chartPreviousClose": 180.0},
    "timestamp": [1764513000, 1764599400, 1764685800],
    "indicators": {"quote": [{"close": [185.0, None, 189.0]}]},
    "events": {"splits": {"1": {"date": 1764513000, "numerator": 4, "denominator": 1}}},
}], "error": None}}


def test_parse_chart():
    d = parse_chart(CHART)
    assert len(d["closes"]) == 2
    assert d["splits"][0][1] == 4.0


def test_parse_quote_and_spark_shapes():
    q = parse_quote({"quoteResponse": {"result": [
        {"symbol": "AAPL", "regularMarketPrice": 190.0, "regularMarketPreviousClose": 188.0,
         "regularMarketTime": 1764709200, "currency": "USD", "marketState": "REGULAR"},
        {"symbol": "VUSA.L", "regularMarketPrice": 9100.0, "currency": "GBp"},
    ]}})
    assert q["AAPL"]["previous_close"] == 188.0
    assert q["VUSA.L"]["currency"] == "GBp"
    s1 = parse_spark({"spark": {"result": [{"symbol": "AAPL", "response": [CHART["chart"]["result"][0]]}]}})
    assert s1["AAPL"]["price"] == 190.5
    s2 = parse_spark({"MSFT": {"symbol": "MSFT", "timestamp": [1, 2], "close": [400.0, 410.0], "chartPreviousClose": 395}})
    assert s2["MSFT"]["price"] == 410.0 and s2["MSFT"]["previous_close"] == 400.0


def test_to_stooq():
    assert to_stooq("AAPL") == "aapl.us"
    assert to_stooq("CDR.WA") == "cdr"
    assert to_stooq("EURPLN=X") == "eurpln"
    assert to_stooq("^GSPC") == "^spx"
    assert to_stooq("VUSA.L") is None  # pensy – nie ryzykujemy złego przeliczenia


# ---------------------------------------------------------------- odporność na 429


class FakeResp:
    def __init__(self, status, payload=None, text=""):
        self.status_code, self._p, self.text = status, payload, text

    def json(self):
        return self._p


class FakeHttp:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, params=None):
        self.calls.append(url)
        return self.responses.pop(0) if self.responses else FakeResp(429)


def test_yahoo_retries_then_succeeds():
    http = FakeHttp([FakeResp(429), FakeResp(200, CHART)])
    y = YahooClient(http=http, sleep=lambda s: None)
    assert y.chart("AAPL", start=date(2026, 1, 1))["meta"]["currency"] == "USD"
    assert len(http.calls) == 2


def test_yahoo_circuit_breaker():
    y = YahooClient(http=FakeHttp([]), sleep=lambda s: None)
    with pytest.raises(RateLimited):
        y.chart("AAPL", start=date(2026, 1, 1))
    assert not y.available()  # po serii 429 przerwa – nie męczymy Yahoo


# ---------------------------------------------------------------- plan: co i kiedy pytamy


def test_plan_tracks_only_needed_symbols(client):
    from test_import import IBKR_CSV, do_import

    from app.db import SessionLocal
    from app.models import MarketMeta
    from app.services import marketdata

    do_import(client, IBKR_CSV.encode(), "U1234567.csv")
    db = SessionLocal()
    # IBKR: AAPL (40 szt.) i VWCE (5 szt.) w portfelu
    now = at(2026, 12, 1, 11, 0, "Europe/Warsaw")  # Xetra otwarta, USA zamknięte
    plan = marketdata.build_plan(db, now)
    assert plan.tracked["AAPL"] == "portfel" and plan.tracked["VWCE.DE"] == "portfel"
    assert plan.tracked["USDPLN=X"] == "waluta" and plan.tracked["EURPLN=X"] == "waluta"
    assert plan.tracked["^GSPC"] == "benchmark"
    # wszystko bez historii → pierwszy raz pobieramy historię i kursy
    assert "AAPL" in plan.history and "AAPL" in plan.quotes

    # symulujemy: historia kompletna, kurs AAPL sprawdzony po wczorajszym zamknięciu USA
    for sym in plan.tracked:
        mm = db.get(MarketMeta, sym) or MarketMeta(symbol=sym)
        mm.history_start, mm.history_until = date(2020, 1, 1), date(2026, 12, 1)
        mm.quote_checked_at = datetime(2026, 12, 1, 6, 0)  # UTC, po zamknięciu USA 30.11
        db.merge(mm)
    db.commit()
    plan = marketdata.build_plan(db, now)
    assert plan.history == {}
    assert "AAPL" not in plan.quotes and "AAPL" in plan.closed_markets  # USA zamknięte → nie pytamy
    assert "VWCE.DE" in plan.quotes  # Xetra otwarta
    assert "EURPLN=X" in plan.quotes  # forex działa
    # weekend: pierwszy cykl po piątkowych zamknięciach pobiera kursy zamknięcia raz...
    weekend = at(2026, 12, 6, 3, 0, "Europe/Warsaw")
    plan = marketdata.build_plan(db, weekend)
    assert "AAPL" in plan.quotes
    # ...a gdy już je mamy, do poniedziałku nie idzie żadne zapytanie
    for sym in plan.tracked:
        mm = db.get(MarketMeta, sym)
        mm.quote_checked_at = datetime(2026, 12, 5, 12, 0)
        mm.history_until = date(2026, 12, 4)  # historia dociągnięta do piątkowej sesji
    db.commit()
    plan = marketdata.build_plan(db, weekend)
    assert plan.quotes == [] and plan.history == {}
    db.close()


def test_cycle_falls_back_to_stooq(client, monkeypatch):
    from test_import import IBKR_CSV, do_import

    from app import config
    from app.db import SessionLocal
    from app.models import MarketMeta, PriceHistory
    from app.services import marketdata, providers

    do_import(client, IBKR_CSV.encode(), "U1234567.csv")
    monkeypatch.setattr(config, "MARKET_DATA_PROVIDER", "yahoo")

    class DeadYahoo:
        blocked_until = None

        def available(self):
            return True

        def chart(self, *a, **k):
            raise RateLimited("429")

        def quotes(self, symbols):
            raise RateLimited("429")

    class FakeStooq:
        def available(self):
            return True

        def daily(self, symbol, start):
            return {date(2026, 11, 27): 100.0, date(2026, 11, 30): 101.0}

        def quotes(self, symbols):
            return {s: {"price": 102.0, "previous_close": None, "time": datetime.now(timezone.utc)} for s in symbols}

    monkeypatch.setattr(marketdata, "yahoo", lambda: DeadYahoo())
    monkeypatch.setattr(marketdata, "stooq", lambda: FakeStooq())
    db = SessionLocal()
    res = marketdata.run_cycle(db, force=True)
    mm = db.get(MarketMeta, "AAPL")
    # akcje: bieżący kurs ze Stooq, ale bez historii (Stooq koryguje ją o dywidendy)
    assert mm.source == "stooq" and mm.last_price == 102.0
    assert db.query(PriceHistory).filter_by(symbol="AAPL").count() == 0
    assert "dywidendy" in (mm.error or "") or mm.history_start is None
    # waluty i indeksy: historia ze Stooq jest bezpieczna
    assert db.query(PriceHistory).filter_by(symbol="USDPLN=X").count() == 2
    assert db.get(MarketMeta, "USDPLN=X").previous_close == 101.0
    assert res["quotes_updated"] == res["quotes_requested"]
    db.close()
