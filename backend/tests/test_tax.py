"""Podatek Belki – przykłady policzone ręcznie."""
from datetime import date

import pytest


def _setup(accounts, instruments, txs, nbp=None):
    from app.db import SessionLocal
    from app.models import Account, Instrument, PriceHistory, Transaction

    db = SessionLocal()
    acc_ids, inst_ids = {}, {}
    for key, (ccy, typ, broker) in accounts.items():
        a = Account(name=key, broker=broker, currency=ccy, account_type=typ, external_number=key)
        db.add(a)
        db.flush()
        acc_ids[key] = a.id
    for key, kw in instruments.items():
        i = Instrument(symbol=key, **kw)
        db.add(i)
        db.flush()
        inst_ids[key] = i.id
    for n, (acc, typ, d, amount, ccy, inst, qty, price) in enumerate(txs):
        db.add(Transaction(account_id=acc_ids[acc], instrument_id=inst_ids.get(inst), type=typ, date=d, amount=amount,
                           currency=ccy, quantity=qty, price=price, fingerprint=f"t{n}"))
    for ccy, pts in (nbp or {}).items():
        for d, v in pts.items():
            db.add(PriceHistory(symbol=f"NBP:{ccy}", date=d, close=v))
    db.commit()
    return db


def test_usd_trade_uses_nbp_rate_from_previous_business_day(client):
    from app.models import TxType
    from app.services import tax

    db = _setup(
        {"IB": ("USD", "STANDARD", "IBKR")},
        {"AAPL": {"currency": "USD", "yahoo_symbol": "AAPL"}},
        [
            ("IB", TxType.DEPOSIT, date(2025, 3, 3), 2000, "USD", None, None, None),
            ("IB", TxType.BUY, date(2025, 3, 10), -1001, "USD", "AAPL", 10, 100),   # poniedziałek
            ("IB", TxType.SELL, date(2025, 6, 2), 1499, "USD", "AAPL", 10, 150),    # poniedziałek
        ],
        nbp={"USD": {date(2025, 3, 7): 3.90, date(2025, 3, 10): 3.80, date(2025, 5, 30): 3.75, date(2025, 6, 2): 3.70}},
    )
    r = tax.compute(db, 2025, fetch_rates=False)
    assert r["section_c"]["przychod"] == pytest.approx(1499 * 3.75)   # kurs z piątku 30.05
    assert r["section_c"]["koszty"] == pytest.approx(1001 * 3.90)     # kurs z piątku 7.03, nie z dnia zakupu
    assert r["section_d"]["podstawa"] == 1717                          # 1717,35 → 1717 zł
    assert r["section_d"]["podatek"] == 326                            # 19% × 1717 = 326,23 → 326 zł
    assert r["sales"][0]["rate_source"] == "NBP"
    db.close()


def test_pln_settled_trade_losses_carry_forward_and_ike_excluded(client):
    from app.models import TxType
    from app.services import tax

    db = _setup(
        {"XTB_PLN": ("PLN", "STANDARD", "XTB"), "IKE": ("PLN", "IKE", "XTB")},
        {"NVDA": {"currency": "USD", "yahoo_symbol": "NVDA"}, "GOLD (CFD)": {"currency": "PLN", "asset_type": "CFD"}},
        [
            ("XTB_PLN", TxType.DEPOSIT, date(2024, 1, 2), 10000, "PLN", None, None, None),
            ("XTB_PLN", TxType.CFD_RESULT, date(2024, 11, 13), -700, "PLN", "GOLD (CFD)", None, None),
            ("XTB_PLN", TxType.CFD_SWAP, date(2024, 11, 13), -100, "PLN", "GOLD (CFD)", None, None),
            # konto PLN kupuje akcje w USD: koszt i przychód po faktycznych kwotach w PLN, bez kursu NBP
            ("XTB_PLN", TxType.BUY, date(2025, 2, 3), -4000, "PLN", "NVDA", 10, 100),
            ("XTB_PLN", TxType.SELL, date(2025, 9, 1), 5500, "PLN", "NVDA", 10, 140),
            # IKE – nie wchodzi do PIT-38
            ("IKE", TxType.DEPOSIT, date(2025, 1, 2), 1000, "PLN", None, None, None),
            ("IKE", TxType.BUY, date(2025, 1, 3), -1000, "PLN", "NVDA", 5, 50),
            ("IKE", TxType.SELL, date(2025, 3, 3), 3000, "PLN", "NVDA", 5, 150),
        ],
    )
    r24 = tax.compute(db, 2024, fetch_rates=False)
    assert r24["section_c"]["strata"] == pytest.approx(800)
    r = tax.compute(db, 2025, fetch_rates=False)
    assert r["section_c"]["dochod"] == pytest.approx(1500)  # IKE pominięte
    assert r["losses"]["deducted"] == pytest.approx(800)
    assert r["section_d"]["podstawa"] == 700 and r["section_d"]["podatek"] == 133
    assert "IKE" in r["excluded_accounts"]
    no_loss = tax.compute(db, 2025, use_losses=False, fetch_rates=False)
    assert no_loss["section_d"]["podstawa"] == 1500
    db.close()


def test_foreign_dividends_credit_limited_by_treaty_and_gpw_skipped(client):
    from app.models import TxType
    from app.services import tax

    db = _setup(
        {"IB": ("USD", "STANDARD", "IBKR"), "XTB_PLN": ("PLN", "STANDARD", "XTB")},
        {
            "MSFT": {"currency": "USD", "yahoo_symbol": "MSFT", "isin": "US5949181045"},
            "7769.TW": {"currency": "TWD", "yahoo_symbol": "7769.TW", "isin": "TW0007769002"},
            "XTB.WA": {"currency": "PLN", "yahoo_symbol": "XTB.WA"},
        },
        [
            ("IB", TxType.DIVIDEND, date(2026, 9, 10), 10.0, "USD", "MSFT", None, None),
            ("IB", TxType.WITHHOLDING_TAX, date(2026, 9, 10), -1.5, "USD", "MSFT", None, None),   # 15% = limit UPO
            ("IB", TxType.DIVIDEND, date(2026, 8, 28), 100.0, "TWD", "7769.TW", None, None),
            ("IB", TxType.WITHHOLDING_TAX, date(2026, 8, 28), -21.0, "TWD", "7769.TW", None, None),  # 21% > 10% z UPO
            ("IB", TxType.DIVIDEND, date(2026, 3, 12), 2.0, "USD", "MSFT", None, None),
            ("IB", TxType.WITHHOLDING_TAX, date(2026, 3, 12), -0.3, "USD", "MSFT", None, None),
            ("IB", TxType.DIVIDEND, date(2026, 3, 20), -2.0, "USD", "MSFT", None, None),          # storno
            ("IB", TxType.WITHHOLDING_TAX, date(2026, 3, 20), 0.3, "USD", "MSFT", None, None),
            ("XTB_PLN", TxType.DIVIDEND, date(2026, 6, 25), 16.35, "PLN", "XTB.WA", None, None),
            ("XTB_PLN", TxType.WITHHOLDING_TAX, date(2026, 6, 25), -3.11, "PLN", "XTB.WA", None, None),
        ],
        nbp={"USD": {date(2026, 3, 11): 4.0, date(2026, 9, 9): 4.0}, "TWD": {date(2026, 8, 26): 0.12}},
    )
    r = tax.compute(db, 2026, fetch_rates=False)
    rows = {d["symbol"]: d for d in r["dividends"]}
    assert set(rows) == {"MSFT", "7769.TW"}  # dywidenda z GPW rozliczona przez płatnika
    assert rows["MSFT"]["to_pay"] == pytest.approx(0.04 * 40.0)        # 19% − 15% od 40 zł
    assert rows["7769.TW"]["credit"] == pytest.approx(0.10 * 12.0)     # odliczenie tylko do 10%
    assert rows["7769.TW"]["to_pay"] == pytest.approx(0.09 * 12.0)
    assert rows["7769.TW"]["excess_wht"] == pytest.approx(0.11 * 12.0)
    assert r["section_g"]["to_pay"] == round(1.6 + 1.08)               # 2,68 → 3 zł
    assert r["skipped"]["gpw_dividends"] == pytest.approx(16.35)
    db.close()


def test_round_pln():
    from app.services.tax import round_pln

    assert round_pln(1717.49) == 1717 and round_pln(1717.5) == 1718 and round_pln(0.49) == 0


def test_nbp_ensure_fetches_only_missing_range(client, monkeypatch):
    from app import config
    from app.db import SessionLocal
    from app.services import nbp

    calls = []

    def fake_fetch(ccy, a, b):
        calls.append((ccy, a, b))
        return {a: 4.0, b: 4.1}

    monkeypatch.setattr(config, "MARKET_DATA_PROVIDER", "yahoo")
    monkeypatch.setattr(nbp, "_fetch", fake_fetch)
    db = SessionLocal()
    assert nbp.ensure(db, {"USD", "PLN"}, date(2024, 1, 15), date(2024, 12, 31)) == {}
    assert calls == [("USD", date(2024, 1, 1), date(2024, 12, 31))]
    nbp.ensure(db, {"USD"}, date(2024, 1, 15), date(2024, 12, 31))
    assert len(calls) == 1  # nic nowego
    nbp.ensure(db, {"USD"}, date(2024, 1, 15), date(2025, 3, 31))
    assert calls[-1] == ("USD", date(2024, 12, 24), date(2025, 3, 31))
    assert nbp.load(db, {"USD"})["USD"][0] == (date(2024, 1, 1), 4.0)
    db.close()
