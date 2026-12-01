from datetime import date, timedelta

import pandas as pd
import pytest

from app.models import AssetType, Category, TxType
from app.services import engine as E


class FakeMD:
    def __init__(self, prices=None, fx=None, last=None):
        self.prices = prices or {}
        self.fx = fx or {}
        self.last = last or {}

    def price_series(self, iid):
        d = self.prices.get(iid, {})
        return pd.Series({pd.Timestamp(k): v for k, v in d.items()}, dtype=float)

    def last_price(self, iid):
        return self.last.get(iid, (None, None))

    def fx_series(self, a, b):
        if (a, b) in self.fx:
            return pd.Series({pd.Timestamp(k): v for k, v in self.fx[(a, b)].items()}, dtype=float)
        if (b, a) in self.fx:
            return 1 / pd.Series({pd.Timestamp(k): v for k, v in self.fx[(b, a)].items()}, dtype=float)
        return pd.Series(dtype=float)


D = lambda n: date(2024, 1, 1) + timedelta(days=n)  # noqa: E731
X = E.Inst(1, "XXX", "PLN")
INSTS = {1: X}


def tx(i, typ, d, amount, ccy="PLN", **kw):
    return E.Tx(id=i, account_id=1, type=typ, date=d, amount=amount, currency=ccy, **kw)


def test_xirr_one_year():
    r = E.xirr([(date(2023, 1, 1), -1000), (date(2024, 1, 1), 1100)])
    assert r == pytest.approx(0.10, abs=1e-6)


def test_simple_gain():
    txs = [
        tx(1, TxType.DEPOSIT, D(0), 1000),
        tx(2, TxType.BUY, D(0), -1000, instrument_id=1, quantity=10, price=100),
    ]
    md = FakeMD(prices={1: {D(0): 100, D(10): 110}})
    val = E.valuate(txs, INSTS, md, E.Options(), today=D(10))
    assert val.value.iloc[-1] == pytest.approx(1100)
    res = E.period_result(val, val.idx[0].date(), D(10))
    assert res.profit == pytest.approx(100)
    assert res.simple == pytest.approx(0.10)
    assert res.twr_period == pytest.approx(0.10)
    assert res.mwr_period == pytest.approx(0.10, abs=1e-6)


def test_twr_vs_mwr_with_flows():
    txs = [
        tx(1, TxType.DEPOSIT, D(0), 1000),
        tx(2, TxType.BUY, D(0), -1000, instrument_id=1, quantity=10, price=100),
        tx(3, TxType.DEPOSIT, D(2), 2000),
        tx(4, TxType.BUY, D(2), -2000, instrument_id=1, quantity=10, price=200),
    ]
    md = FakeMD(prices={1: {D(0): 100, D(1): 200, D(2): 200, D(3): 100}})
    val = E.valuate(txs, INSTS, md, E.Options(), today=D(3))
    res = E.period_result(val, val.idx[0].date(), D(3))
    assert res.value_end == pytest.approx(2000)
    assert res.net_flows == pytest.approx(3000)
    assert res.profit == pytest.approx(-1000)
    assert res.twr_period == pytest.approx(0.0, abs=1e-12)  # +100% potem -50%
    assert res.simple == pytest.approx(-1000 / 3000)
    assert res.mwr_period < -0.3  # duża wpłata przed spadkiem → MWR mocno ujemne


def test_fifo_realized():
    txs = [
        tx(1, TxType.DEPOSIT, D(0), 10000),
        tx(2, TxType.BUY, D(0), -1000, instrument_id=1, quantity=10, price=100),
        tx(3, TxType.BUY, D(1), -2000, instrument_id=1, quantity=10, price=200),
        tx(4, TxType.SELL, D(2), 4500, instrument_id=1, quantity=15, price=300),
    ]
    md = FakeMD(prices={1: {D(0): 100, D(1): 200, D(2): 300}})
    val = E.valuate(txs, INSTS, md, E.Options(), today=D(2))
    rr = E.realized_report(val, INSTS, "PLN")
    assert rr[0]["cost"] == pytest.approx(2000)
    assert rr[0]["result"] == pytest.approx(2500)
    pos = E.positions(val, INSTS, md, E.Options(), D(2))
    assert pos[0]["quantity"] == pytest.approx(5)
    assert pos[0]["cost"] == pytest.approx(1000)
    assert not val.ledger.issues


def test_oversell_is_reported():
    txs = [
        tx(2, TxType.BUY, D(0), -1000, instrument_id=1, quantity=10, price=100),
        tx(4, TxType.SELL, D(2), 1500, instrument_id=1, quantity=15, price=100),
    ]
    val = E.valuate(txs, INSTS, FakeMD(prices={1: {D(0): 100}}), E.Options(), today=D(2))
    assert val.ledger.issues


def test_split_keeps_cost_and_value():
    txs = [
        tx(1, TxType.DEPOSIT, D(0), 1000),
        tx(2, TxType.BUY, D(0), -1000, instrument_id=1, quantity=10, price=100),
        tx(3, TxType.CORPORATE_ACTION, D(5), 0, instrument_id=1, quantity=30, group_id="s1"),
    ]
    # ceny niekorygowane: przed splitem 100, po splicie 25
    md = FakeMD(prices={1: {D(0): 100, D(4): 100, D(5): 25, D(6): 25}})
    val = E.valuate(txs, INSTS, md, E.Options(), today=D(6))
    assert val.value.iloc[-1] == pytest.approx(1000)
    assert val.value.loc[pd.Timestamp(D(4))] == pytest.approx(1000)
    pos = E.positions(val, INSTS, md, E.Options(), D(6))
    assert pos[0]["quantity"] == pytest.approx(40)
    assert pos[0]["cost"] == pytest.approx(1000)
    lots = list(val.ledger.lots[(1, 1)])
    assert lots[0].date == D(0)


def test_ticker_change_moves_lots():
    insts = {1: X, 2: E.Inst(2, "YYY", "PLN")}
    txs = [
        tx(2, TxType.BUY, D(0), -1000, instrument_id=1, quantity=10, price=100),
        tx(3, TxType.CORPORATE_ACTION, D(5), 0, instrument_id=1, quantity=-10, group_id="t1"),
        tx(4, TxType.CORPORATE_ACTION, D(5), 0, instrument_id=2, quantity=10, group_id="t1"),
        tx(5, TxType.SELL, D(6), 1200, instrument_id=2, quantity=10, price=120),
    ]
    md = FakeMD(prices={1: {D(0): 100}, 2: {D(5): 110, D(6): 120}})
    val = E.valuate(txs, insts, md, E.Options(), today=D(6))
    rr = E.realized_report(val, insts, "PLN")
    assert rr[0]["cost"] == pytest.approx(1000)
    assert rr[0]["first_buy"] == D(0).isoformat()
    assert not val.ledger.issues


def test_fx_effect_and_display_currency():
    usd = E.Inst(1, "AAPL", "USD")
    insts = {1: usd}
    # konto PLN kupuje akcję w USD: 10 szt. @ 100 USD przy kursie 4.0 → 4000 PLN
    txs = [
        tx(1, TxType.DEPOSIT, D(0), 4000),
        tx(2, TxType.BUY, D(0), -4000, instrument_id=1, quantity=10, price=100),
    ]
    md = FakeMD(prices={1: {D(0): 100, D(1): 110}}, fx={("USD", "PLN"): {D(0): 4.0, D(1): 4.5}})
    val = E.valuate(txs, insts, md, E.Options(currency="PLN"), today=D(1))
    assert val.value.iloc[-1] == pytest.approx(10 * 110 * 4.5)
    pos = E.positions(val, insts, md, E.Options(currency="PLN"), D(1))[0]
    assert pos["unrealized"] == pytest.approx(4950 - 4000)
    assert pos["price_effect"] == pytest.approx(10 * 10 * 4.5)
    assert pos["fx_effect"] == pytest.approx(950 - 450)
    # ta sama historia w USD
    val_usd = E.valuate(txs, insts, md, E.Options(currency="USD"), today=D(1))
    assert val_usd.value.iloc[-1] == pytest.approx(1100)
    res = E.period_result(val_usd, val_usd.idx[0].date(), D(1))
    assert res.profit == pytest.approx(100)


def test_excluding_dividends_treats_them_as_flows():
    txs = [
        tx(1, TxType.DEPOSIT, D(0), 1000),
        tx(2, TxType.BUY, D(0), -1000, instrument_id=1, quantity=10, price=100),
        tx(3, TxType.DIVIDEND, D(3), 50, instrument_id=1),
        tx(4, TxType.WITHHOLDING_TAX, D(3), -7.5, instrument_id=1),
    ]
    md = FakeMD(prices={1: {D(0): 100}})
    inc = E.valuate(txs, INSTS, md, E.Options(), today=D(5))
    r_inc = E.period_result(inc, inc.idx[0].date(), D(5))
    assert r_inc.profit == pytest.approx(42.5)
    opts = E.Options(include={Category.DIVIDENDS: False, Category.INTEREST: True, Category.FEES: True, Category.CFD: True})
    exc = E.valuate(txs, INSTS, md, opts, today=D(5))
    r_exc = E.period_result(exc, exc.idx[0].date(), D(5))
    assert r_exc.profit == pytest.approx(0.0)
    assert r_exc.twr_period == pytest.approx(0.0)


def test_cfd_unrealized_and_exclusion():
    cfd = E.Inst(1, "US500", "USD", asset_type=AssetType.CFD)
    insts = {1: cfd}
    txs = [
        tx(1, TxType.DEPOSIT, D(0), 1000, "USD"),
        tx(2, TxType.CFD_OPEN, D(1), 0, "USD", instrument_id=1, quantity=2, price=100, group_id="p1"),
    ]
    md = FakeMD(prices={1: {D(1): 100, D(2): 105}})
    val = E.valuate(txs, insts, md, E.Options(currency="USD"), today=D(2))
    assert val.value.iloc[-1] == pytest.approx(1010)
    opts = E.Options(currency="USD", include={Category.DIVIDENDS: True, Category.INTEREST: True, Category.FEES: True, Category.CFD: False})
    val2 = E.valuate(txs, insts, md, opts, today=D(2))
    assert val2.value.iloc[-1] == pytest.approx(1000)


def test_drawdown():
    idx = pd.date_range("2024-01-01", periods=5, freq="D")
    s = pd.Series([1.0, 1.2, 0.9, 1.0, 1.3], index=idx)
    dd = E.drawdown(s)
    assert dd["max_drawdown"] == pytest.approx(0.9 / 1.2 - 1)
    assert dd["peak_date"] == "2024-01-02"
    assert dd["recovery_date"] == "2024-01-05"


def test_internal_transfer_is_neutral_for_portfolio():
    txs = [
        tx(1, TxType.DEPOSIT, D(0), 1000),
        E.Tx(id=2, account_id=1, type=TxType.TRANSFER, date=D(2), amount=-500, currency="PLN"),
        E.Tx(id=3, account_id=2, type=TxType.TRANSFER, date=D(2), amount=500, currency="PLN"),
    ]
    val = E.valuate(txs, INSTS, FakeMD(), E.Options(), today=D(3))
    res = E.period_result(val, val.idx[0].date(), D(3))
    assert res.net_flows == pytest.approx(1000)
    assert res.profit == pytest.approx(0)
    only2 = E.valuate(txs, INSTS, FakeMD(), E.Options(account_ids={2}), today=D(3))
    assert E.period_result(only2, only2.idx[0].date(), D(3)).net_flows == pytest.approx(500)


def test_foreign_cash_is_revalued_at_current_fx():
    # wpłata 400 PLN, przewalutowanie na 100 USD po 4.0; potem USD drożeje do 4.5 – gotówka w PLN rośnie
    txs = [
        tx(1, TxType.DEPOSIT, D(0), 400),
        E.Tx(id=2, account_id=1, type=TxType.FX, date=D(1), amount=-400, currency="PLN", group_id="fx1"),
        E.Tx(id=3, account_id=1, type=TxType.FX, date=D(1), amount=100, currency="USD", group_id="fx1"),
    ]
    md = FakeMD(fx={("USD", "PLN"): {D(0): 4.0, D(1): 4.0, D(5): 4.5}})
    val = E.valuate(txs, INSTS, md, E.Options(currency="PLN"), today=D(5))
    assert val.cash.iloc[-1] == pytest.approx(450)
    res = E.period_result(val, val.idx[0].date(), D(5))
    assert res.profit == pytest.approx(50)  # zysk kursowy na gotówce
    # ta sama historia w USD: 100 USD gotówki, wpłata 400 PLN = 100 USD
    val_usd = E.valuate(txs, INSTS, md, E.Options(currency="USD"), today=D(5))
    assert val_usd.cash.iloc[-1] == pytest.approx(100)


def test_position_cycles_group_buys_and_split_reentries():
    # kupno 10, dokupienie 5, sprzedaż 8, sprzedaż 7 (zamknięcie) → jedna pozycja; potem ponowne kupno 3 i sprzedaż 1 (otwarta)
    txs = [
        tx(1, TxType.DEPOSIT, D(0), 10000),
        tx(2, TxType.BUY, D(0), -1000, instrument_id=1, quantity=10, price=100),
        tx(3, TxType.BUY, D(5), -600, instrument_id=1, quantity=5, price=120),
        tx(4, TxType.SELL, D(10), 1200, instrument_id=1, quantity=8, price=150),
        tx(5, TxType.SELL, D(12), 1050, instrument_id=1, quantity=7, price=150),
        tx(6, TxType.DIVIDEND, D(30), 20, instrument_id=1),  # wypłacona po sprzedaży – należy do pierwszej pozycji
        tx(7, TxType.BUY, D(40), -330, instrument_id=1, quantity=3, price=110),
        tx(8, TxType.SELL, D(45), 115, instrument_id=1, quantity=1, price=115),
    ]
    md = FakeMD(prices={1: {D(0): 100}})
    val = E.valuate(txs, INSTS, md, E.Options(), today=D(50))
    rr = E.realized_report(val, INSTS, "PLN")
    cycles = E.position_cycles(E.filter_txs(txs, E.Options()), rr, INSTS, val.fx, "PLN")
    closed = [c for c in cycles if not c["open"]]
    opened = [c for c in cycles if c["open"]]
    assert len(closed) == 1 and len(opened) == 1
    c = closed[0]
    assert c["start"] == D(0).isoformat() and c["end"] == D(12).isoformat()
    assert c["bought"] == pytest.approx(15) and c["sold"] == pytest.approx(15)
    assert c["proceeds"] == pytest.approx(2250) and c["cost"] == pytest.approx(1600)
    assert c["result"] == pytest.approx(650) and len(c["sells"]) == 2
    assert c["dividends"] == pytest.approx(20)
    assert opened[0]["sold"] == pytest.approx(1) and opened[0]["cost"] == pytest.approx(110)



def test_return_series_end_matches_period_result():
    txs = [
        tx(1, TxType.DEPOSIT, D(0), 1000),
        tx(2, TxType.BUY, D(0), -1000, instrument_id=1, quantity=10, price=100),
        tx(3, TxType.DEPOSIT, D(40), 2000),
        tx(4, TxType.BUY, D(40), -2000, instrument_id=1, quantity=10, price=200),
    ]
    md = FakeMD(prices={1: {D(0): 100, D(20): 200, D(40): 200, D(90): 150}})
    val = E.valuate(txs, INSTS, md, E.Options(), today=D(90))
    s0 = val.idx[0].date()
    rs = E.return_series(val.value, val.flows, s0, D(90))
    res = E.period_result(val, s0, D(90))
    last = rs.iloc[-1]
    assert last["twr"] == pytest.approx(res.twr_period)
    assert last["simple"] == pytest.approx(res.simple)
    assert last["mwr"] == pytest.approx(res.mwr_period, rel=1e-6)
    assert rs["mwr"].notna().sum() >= 2


def test_constant_fx_removes_currency_effect():
    usd = E.Inst(1, "AAPL", "USD")
    txs = [
        tx(1, TxType.DEPOSIT, D(0), 4000),
        tx(2, TxType.BUY, D(0), -4000, instrument_id=1, quantity=10, price=100),
    ]
    md = FakeMD(prices={1: {D(0): 100, D(10): 110}}, fx={("USD", "PLN"): {D(0): 4.0, D(10): 3.6}})
    with_fx = E.valuate(txs, {1: usd}, md, E.Options(currency="PLN"), today=D(10))
    r1 = E.period_result(with_fx, with_fx.idx[0].date(), D(10))
    assert r1.twr_period == pytest.approx(1.1 * 3.6 / 4.0 - 1)  # cena +10%, dolar −10%
    no_fx = E.valuate(txs, {1: usd}, md, E.Options(currency="PLN", fx_constant=True), today=D(10))
    r2 = E.period_result(no_fx, no_fx.idx[0].date(), D(10))
    assert r2.twr_period == pytest.approx(0.10)
