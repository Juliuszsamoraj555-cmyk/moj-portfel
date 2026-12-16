from datetime import date, datetime
from io import BytesIO

import pytest
from openpyxl import Workbook

IBKR_CSV = """Statement,Header,Field Name,Field Value
Statement,Data,Period,"January 1, 2024 - December 31, 2024"
Account Information,Header,Field Name,Field Value
Account Information,Data,Account,U1234567
Account Information,Data,Base Currency,USD
Financial Instrument Information,Header,Asset Category,Symbol,Description,Conid,Security ID,Listing Exch,Multiplier,Type,Code
Financial Instrument Information,Data,Stocks,AAPL,APPLE INC,265598,US0378331005,NASDAQ,1,COMMON,
Financial Instrument Information,Data,Stocks,VWCE,VANGUARD FTSE ALL-WORLD,123,IE00BK5BQT80,IBIS2,1,ETF,
Deposits & Withdrawals,Header,Currency,Settle Date,Description,Amount
Deposits & Withdrawals,Data,USD,2024-01-05,Electronic Fund Transfer,5000
Deposits & Withdrawals,Data,Total,,,5000
Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,Date/Time,Quantity,T. Price,C. Price,Proceeds,Comm/Fee,Basis,Realized P/L,MTM P/L,Code
Trades,Data,Order,Stocks,USD,AAPL,"2024-01-08, 10:00:00",10,180,181,-1800,-1,1801,0,10,O
Trades,Data,Order,Stocks,USD,AAPL,"2024-01-08, 10:00:00",10,180,181,-1800,-1,1801,0,10,O
Trades,SubTotal,,Stocks,USD,AAPL,,20,,,-3600,-2,3602,0,20,
Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,Date/Time,Quantity,T. Price,,Proceeds,Comm in USD,,,,Code
Trades,Data,Order,Forex,USD,EUR.USD,"2024-01-09, 10:00:00",1000,1.09,,-1090,-2,,,,
Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,Date/Time,Quantity,T. Price,C. Price,Proceeds,Comm/Fee,Basis,Realized P/L,MTM P/L,Code
Trades,Data,Order,Stocks,EUR,VWCE,"2024-01-10, 10:00:00",5,110,110,-550,-1.25,551.25,0,0,O
Dividends,Header,Currency,Date,Description,Amount
Dividends,Data,USD,2024-02-15,AAPL(US0378331005) Cash Dividend USD 0.24 per Share (Ordinary Dividend),4.8
Dividends,Data,Total,,,4.8
Withholding Tax,Header,Currency,Date,Description,Amount,Code
Withholding Tax,Data,USD,2024-02-15,AAPL(US0378331005) Cash Dividend USD 0.24 per Share - US Tax,-0.72,
Corporate Actions,Header,Asset Category,Currency,Report Date,Date/Time,Description,Quantity,Proceeds,Value,Realized P/L,Code
Corporate Actions,Data,Stocks,USD,2024-06-10,"2024-06-10, 20:25:00","AAPL(US0378331005) Split 2 for 1 (AAPL, APPLE INC, US0378331005)",20,0,0,0,
Open Positions,Header,DataDiscriminator,Asset Category,Currency,Symbol,Quantity,Mult,Cost Price,Cost Basis,Close Price,Value,Unrealized P/L,Code
Open Positions,Data,Summary,Stocks,USD,AAPL,40,1,90.05,3602,95,3800,198,
Open Positions,Data,Summary,Stocks,EUR,VWCE,5,1,110.25,551.25,120,600,48.75,
Cash Report,Header,Currency Summary,Currency,Total,Securities,Futures,Month to Date,Year to Date
Cash Report,Data,Starting Cash,USD,0,0,0,,
Cash Report,Data,Ending Cash,USD,310.08,310.08,0,,
Cash Report,Data,Ending Cash,EUR,448.75,448.75,0,,
"""


def _xtb_header(ws, number, title, date_label="Date from (UTC)"):
    ws.append(["Account number", number])
    ws.append([title, ""])
    ws.append([date_label, datetime(2006, 1, 1)])
    ws.append(["Date to (UTC)", datetime(2026, 12, 1, 18, 2, 30)])


def xtb_file(balance=2612.21) -> bytes:
    """Struktura jak w prawdziwym eksporcie xStation 5 (12.2026)."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Closed Positions"
    _xtb_header(ws, "12345678", "Closed Positions")
    ws.append(["Instrument", "Ticker", "Category", "Type", "Volume", "Open Price", "Open Time (UTC)", "Close Price",
               "Close Time (UTC)", "Product", "Profit/Loss"])
    cash = wb.create_sheet("Cash Operations")
    _xtb_header(cash, "12345678", "Cash Operations")
    cash.append(["Type", "Instrument", "Ticker", "Category", "Time", "Amount", "ID", "Comment", "Product", "Position ID"])
    rows = [
        ("Deposit", "", "", "", datetime(2024, 1, 2, 10), 10000, "1", "PAYU deposit, id=1", "My Trades", ""),
        # starszy format komentarza (bez tickera)
        ("Stock purchase", "Apple", "AAPL.US", "STOCK", datetime(2024, 1, 3, 15, 30), -6000, "2", "OPEN BUY 10 @ 150.00", "My Trades", "p1"),
        # nowszy format z tickerem i częściowym wykonaniem
        ("Stock purchase", "CD Projekt", "CDR.PL", "STOCK", datetime(2024, 1, 4, 10), -1500, "3", "OPEN BUY CDR.PL 15/20 @ 100.00", "My Trades", "p2"),
        ("Stock purchase", "CD Projekt", "CDR.PL", "STOCK", datetime(2024, 1, 4, 10), -500, "4", "OPEN BUY CDR.PL 5/20 @ 100.00", "My Trades", "p2"),
        ("Dividend", "Apple", "AAPL.US", "STOCK", datetime(2024, 2, 15, 10), 9.6, "5", "AAPL.US USD 0.2400/ SHR", "My Trades", ""),
        ("Withholding tax", "Apple", "AAPL.US", "STOCK", datetime(2024, 2, 15, 10), -1.44, "6", "AAPL.US USD WHT 15%", "My Trades", ""),
        ("Stock sell", "CD Projekt", "CDR.PL", "STOCK", datetime(2024, 3, 1, 10), 600, "7", "CLOSE BUY 5/20 @ 120.00", "My Trades", "p2"),
        ("Free funds interest", "", "", "", datetime(2024, 3, 1, 12), 5, "8", "Free-funds Interest 2024-02", "My Trades", ""),
        ("Free funds interest tax", "", "", "", datetime(2024, 3, 1, 12), -0.95, "9", "Free-funds Interest Tax 2024-02", "My Trades", ""),
        ("SEC fee", "Apple", "AAPL.US", "STOCK", datetime(2024, 3, 2, 12), 0.0, "10", "Sec Fee adj AAPL.US 20240301", "My Trades", ""),
    ]
    for r in rows:
        cash.append(list(r))
    cash.append(["Total", None, None, None, None, balance, None, None, None, None])
    op = wb.create_sheet("Open Positions")
    op.append(["Account number", "12345678"])
    op.append(["Open Positions", ""])
    op.append(["Data as of report generated", datetime(2026, 12, 1, 18, 2, 33)])
    op.append(["Product", "Metric", "Amount", "Currency"])
    op.append(["My Trades", "Open position value", 3850, "PLN"])
    op.append([])
    op.append(["Note", "Summary values"])
    op.append(["Product", "Instrument/Position", "Ticker", "Category", "Type", "Volume", "Value", "Current price",
               "Open price", "Open time (UTC)"])
    op.append(["My Trades", "Apple", "AAPL.US", "STOCK", "", 10.0, 1900, "", 150.0, ""])
    op.append(["My Trades", "p1", "AAPL.US", "", "BUY", 10.0, 1900, 190, 150.0, datetime(2024, 1, 3, 15, 30)])
    op.append(["My Trades", "CD Projekt", "CDR.PL", "STOCK", "", 15.0, 1950, "", 100.0, ""])
    op.append(["My Trades", "p2", "CDR.PL", "", "BUY", 15.0, 1950, 130, 100.0, datetime(2024, 1, 4, 10)])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


XTB_NAME = "PLN_12345678_2006-01-01_2026-12-01.xlsx"


def seed_market(db_url_unused=None):
    from app.db import SessionLocal
    from app.models import MarketMeta, PriceHistory, SplitEvent

    db = SessionLocal()
    data = {
        "USDPLN=X": {date(2024, 1, 1): 4.0},
        "EURPLN=X": {date(2024, 1, 1): 4.3},
        "AAPL": {date(2024, 1, 2): 90.0, date(2024, 7, 1): 95.0},
        "CDR.WA": {date(2024, 1, 2): 100.0, date(2024, 7, 1): 130.0},
        "VWCE.DE": {date(2024, 1, 2): 110.0, date(2024, 7, 1): 120.0},
    }
    ccy = {"USDPLN=X": "PLN", "EURPLN=X": "PLN", "AAPL": "USD", "CDR.WA": "PLN", "VWCE.DE": "EUR"}
    for sym, pts in data.items():
        db.merge(MarketMeta(symbol=sym, currency=ccy[sym], price_divisor=1.0))
        for d, c in pts.items():
            db.add(PriceHistory(symbol=sym, date=d, close=c))
    db.add(SplitEvent(symbol="AAPL", date=date(2024, 6, 10), ratio=2.0))
    db.commit()
    db.close()


def do_import(client, content, name, account_types=None, accept=False):
    r = client.post("/api/imports/preview", files={"files": (name, content)})
    assert r.status_code == 200, r.text
    batch = r.json()
    pv = {**batch["files"][0], "token": batch["token"]}
    r = client.post("/api/imports/commit", json={"token": batch["token"], "account_types": account_types or {}, "accept_issues": accept})
    return pv, r


def test_full_flow(client):
    pv, r = do_import(client, xtb_file(), XTB_NAME, {"XTB:12345678:PLN": "IKE"})
    assert pv["errors"] == []
    assert pv["new_operations"] == 9  # opłata SEC 0,00 pominięta
    assert pv["reconciliation_ok"], pv["reconciliation"]
    assert r.status_code == 200 and r.json()["batches"][0]["status"] == "OK"

    pv, r = do_import(client, IBKR_CSV.encode(), "U1234567.csv")
    assert pv["errors"] == [], pv["errors"]
    assert pv["reconciliation_ok"], pv["reconciliation"]
    assert r.status_code == 200, r.text
    # 2 identyczne transakcje AAPL nie mogą zostać zdeduplikowane jako jedna
    tx = client.get("/api/transactions", params={"type": "BUY"}).json()["rows"]
    assert len([t for t in tx if t["symbol"] == "AAPL" and t["source"] == "IBKR"]) == 2

    # ponowny import tych samych plików nie dubluje operacji
    pv2, _ = do_import(client, IBKR_CSV.encode(), "U1234567.csv")
    assert pv2["new_operations"] == 0 and pv2["duplicates"] == pv["total_operations"]
    pv3, _ = do_import(client, xtb_file(), XTB_NAME)
    assert pv3["new_operations"] == 0

    # AAPL z XTB i z IBKR to jeden instrument
    insts = client.get("/api/instruments").json()
    assert len([i for i in insts if i["yahoo_symbol"] == "AAPL"]) == 1
    accs = client.get("/api/accounts").json()
    assert {a["account_type"] for a in accs} == {"IKE", "STANDARD"}

    seed_market()
    s = client.get("/api/portfolio/summary", params={"currency": "PLN"}).json()
    expected = 50 * 95 * 4.0 + 15 * 130 + 5 * 120 * 4.3 + 2612.21 + 310.08 * 4.0 + 448.75 * 4.3
    assert s["value"] == pytest.approx(expected, rel=1e-9)
    assert s["invested"] == pytest.approx(10000 + 5000 * 4.0)
    assert s["period"]["profit"] == pytest.approx(expected - 30000, rel=1e-9)
    assert s["issues"] == []

    pos = client.get("/api/portfolio/positions", params={"currency": "PLN"}).json()["positions"]
    aapl = next(p for p in pos if p["symbol"] in ("AAPL", "AAPL.US"))
    assert aapl["quantity"] == pytest.approx(50)
    assert aapl["cost"] == pytest.approx(6000 + 3602 * 4.0)

    closed = client.get("/api/portfolio/closed").json()["rows"]
    assert closed[0]["result"] == pytest.approx(600 - 500)

    div = client.get("/api/portfolio/dividends", params={"currency": "PLN"}).json()
    assert div["yearly"]["2024"] == pytest.approx(9.6 - 1.44 + (4.8 - 0.72) * 4.0)

    ana = client.get("/api/portfolio/analysis", params={"benchmarks": "AAPL"}).json()
    assert ana["stats"]["max_drawdown"] is not None
    assert ana["benchmarks"][0]["symbol"] == "AAPL"

    # wycofanie importu
    imports = client.get("/api/imports").json()
    assert client.delete(f"/api/imports/{imports[0]['id']}").status_code == 200


def test_reconciliation_mismatch_requires_acceptance(client):
    pv, r = do_import(client, xtb_file(balance=9999), XTB_NAME)
    assert not pv["reconciliation_ok"]
    assert r.status_code == 400
    r = client.post("/api/imports/commit", json={"token": pv["token"], "accept_issues": True})
    assert r.status_code == 200 and r.json()["batches"][0]["status"] == "DO_WYJASNIENIA"


def test_unknown_xtb_type_is_error(client):
    wb = Workbook()
    ws = wb.active
    ws.title = "Cash Operations"
    _xtb_header(ws, "1", "Cash Operations")
    ws.append(["Type", "Instrument", "Ticker", "Category", "Time", "Amount", "ID", "Comment", "Product", "Position ID"])
    ws.append(["Tajemnicza operacja", "", "", "", datetime(2024, 1, 2, 10), 100, "1", "", "My Trades", ""])
    buf = BytesIO()
    wb.save(buf)
    pv = client.post("/api/imports/preview", files={"files": ("PLN_1_2006-01-01_2026-12-01.xlsx", buf.getvalue())}).json()["files"][0]
    assert pv["errors"] and "Nieznany typ" in pv["errors"][0]["message"]


def test_xtb_real_format_details():
    from app.importers import xtb
    from app.models import TxType

    wb = Workbook()
    ws = wb.active
    ws.title = "Cash Operations"
    _xtb_header(ws, "90000002", "Cash Operations")
    ws.append(["Type", "Instrument", "Ticker", "Category", "Time", "Amount", "ID", "Comment", "Product", "Position ID"])
    rows = [
        # ETF z LSE kupowany z konta USD: kwota/(ilość×cena) ≈ 1 → notowany w USD, nie w GBP
        ("Stock purchase", "iShares", "CSPX.UK", "ETF", datetime(2025, 1, 2), -600.5, "1", "OPEN BUY CSPX.UK 1 @ 600.00", "My Trades", ""),
        # CFD i akcja z tym samym tickerem to różne instrumenty
        ("Close trade", "Take-Two", "TTWO.US", "CFD", datetime(2025, 1, 3), -12.5, "2", "Profit of position #1", "My Trades", ""),
        ("Swap", "Take-Two", "TTWO.US", "CFD", datetime(2025, 1, 3), -0.5, "3", "Swap of position #1", "My Trades", ""),
        ("Stock purchase", "Take-Two", "TTWO.US", "STOCK", datetime(2025, 1, 4), -200, "4", "OPEN BUY TTWO.US 1 @ 200.00", "My Trades", ""),
        ("Correction", "Apple", "AAPL.US", "STOCK", datetime(2025, 1, 5), 0.01, "5", "corr Sec Fee adj AAPL.US 20250103", "My Trades", ""),
        ("Transfer", "", "", "", datetime(2025, 1, 6), 100, "6", "Transfer from 90000009 to 90000002", "My Trades", ""),
    ]
    for r in rows:
        ws.append(list(r))
    ws.append(["Total", None, None, None, None, -713.49, None, None, None, None])
    buf = BytesIO()
    wb.save(buf)
    res = xtb.parse(buf.getvalue(), "USD_90000002_2006-01-01_2026-12-01.xlsx")
    assert res.errors == []
    acc = next(iter(res.accounts.values()))
    assert acc.currency == "USD" and acc.number == "90000002"
    assert res.instruments["CSPX.UK"]["currency"] == "USD"
    assert res.instruments["TTWO.US#CFD"]["asset_type"] == "CFD"
    assert res.instruments["TTWO.US"]["asset_type"] == "STOCK"
    types = [o.type for o in res.ops]
    assert TxType.CFD_RESULT in types and TxType.CFD_SWAP in types
    assert next(o for o in res.ops if "corr Sec" in (o.description or "")).type == TxType.FEE
    assert any("90000009" in w for w in res.warnings)
    assert res.snapshots[acc.key].cash == {"USD": -713.49}


def test_ibkr_transaction_fees_not_double_counted():
    """Opłata z sekcji Transaction Fees jest już w Comm/Fee transakcji (zweryfikowane na prawdziwym wyciągu)."""
    from app.importers import ibkr

    csv_text = IBKR_CSV + (
        "Transaction Fees,Header,Asset Category,Currency,Date/Time,Symbol,Description,Quantity,Trade Price,Amount,Code\n"
        'Transaction Fees,Data,Stocks,USD,"2024-01-08, 10:00:00",AAPL,Some Tax,-1,180,-1,\n'
    )
    res = ibkr.parse(csv_text.encode(), "x.csv")
    assert not any("Some Tax" in (o.description or "") for o in res.ops)


def test_auth_required(client):
    client.post("/api/auth/logout")
    assert client.get("/api/accounts").status_code == 401
    assert client.post("/api/auth/login", json={"password": "zle"}).status_code == 401
    assert client.post("/api/auth/login", json={"password": "tajnehaslo"}).status_code == 200
    assert client.get("/api/accounts").status_code == 200


def test_zip_with_several_accounts(client):
    """Archiwum jak z XTB (folder na konto) + plik IBKR + śmieci – wszystko w jednym imporcie."""
    import zipfile

    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("12345678/" + XTB_NAME, xtb_file())
        z.writestr("ibkr/U1234567.csv", IBKR_CSV)
        z.writestr("__MACOSX/12345678/._" + XTB_NAME, b"junk")
        z.writestr("readme.pdf", b"%PDF")
    r = client.post("/api/imports/preview", files={"files": ("eksport.zip", buf.getvalue())})
    assert r.status_code == 200, r.text
    pv = r.json()
    assert [f["filename"] for f in pv["files"]] == [XTB_NAME, "U1234567.csv"]
    assert any("readme.pdf" in s for s in pv["skipped"])
    assert not pv["has_issues"]
    keys = [a["key"] for f in pv["files"] for a in f["accounts"]]
    r = client.post("/api/imports/commit", json={"token": pv["token"], "account_types": {keys[0]: "IKE"}})
    assert r.status_code == 200, r.text
    assert len(r.json()["batches"]) == 2 and r.json()["inserted"] == pv["new_operations"]
    accs = {a["broker"]: a for a in client.get("/api/accounts").json()}
    assert accs["XTB"]["account_type"] == "IKE"
    # AAPL z obu plików to jeden instrument, także gdy oba importowane naraz
    assert len([i for i in client.get("/api/instruments").json() if i["yahoo_symbol"] == "AAPL"]) == 1
    # ponowne wgranie tej samej paczki – same duplikaty
    pv2 = client.post("/api/imports/preview", files={"files": ("eksport.zip", buf.getvalue())}).json()
    assert pv2["new_operations"] == 0


def test_multiple_files_selected(client):
    r = client.post("/api/imports/preview", files=[("files", (XTB_NAME, xtb_file())), ("files", ("U1234567.csv", IBKR_CSV.encode()))])
    assert r.status_code == 200 and len(r.json()["files"]) == 2


def test_analysis_methods_and_fx_switch(client):
    do_import(client, xtb_file(), XTB_NAME)
    do_import(client, IBKR_CSV.encode(), "U1234567.csv")
    seed_market()
    res = {}
    for m in ("mwr", "twr", "simple"):
        a = client.get("/api/portfolio/analysis", params={"method": m, "benchmarks": "AAPL"}).json()
        assert a["method"] == m and a["stats"]["method"] == m
        res[m] = a
    # TWR: złożenie stóp miesięcznych = stopa za cały okres
    prod = 1.0
    for v in res["twr"]["stats"]["monthly"].values():
        prod *= 1 + v
    assert prod - 1 == pytest.approx(res["twr"]["portfolio"]["twr"], rel=1e-6)
    assert res["mwr"]["stats"]["total_return"] == pytest.approx(res["mwr"]["portfolio"]["mwr"])
    assert res["mwr"]["drawdown"] and res["twr"]["drawdown"]
    # przełącznik walut
    c = client.get("/api/portfolio/analysis", params={"method": "twr", "fx": "constant", "benchmarks": "AAPL"}).json()
    assert c["fx_constant"] is True



def test_reimport_with_different_number_format_is_not_duplicated(client):
    """Ten sam okres IBKR zapisany innym formatem liczb – wcześniej 3 operacje wchodziły drugi raz."""
    do_import(client, IBKR_CSV.encode(), "U1234567.csv")
    reformatted = (IBKR_CSV
                   .replace('"2024-01-08, 10:00:00",10,180,181,-1800,-1,', '"2024-01-08, 10:00:00",10,180.00,181,-1800,-1.000000,')
                   .replace(',5,110,110,-550,-1.25,', ',5,110.0,110,-550,-1.2500001,'))
    pv, r = do_import(client, reformatted.encode(), "U1234567.csv")
    assert pv["new_operations"] == 0, pv["operations"]
    assert pv["soft_duplicates"] == 3
    assert pv["reconciliation_ok"]
    tx = client.get("/api/transactions", params={"type": "BUY"}).json()["rows"]
    assert len([t for t in tx if t["symbol"] == "AAPL"]) == 2  # dwie identyczne transakcje z pliku, bez dubli


def test_genuinely_new_identical_trade_is_kept(client):
    """Nowa transakcja identyczna z wcześniejszą, ale innego dnia lub o innej godzinie – musi wejść."""
    do_import(client, IBKR_CSV.encode(), "U1234567.csv")
    extra = IBKR_CSV.replace(
        'Trades,SubTotal,,Stocks,USD,AAPL,,20,,,-3600,-2,3602,0,20,',
        'Trades,Data,Order,Stocks,USD,AAPL,"2024-01-08, 15:30:00",10,180,181,-1800,-1,1801,0,10,O\n'
        'Trades,SubTotal,,Stocks,USD,AAPL,,30,,,-5400,-3,5403,0,30,')
    pv, _ = do_import(client, extra.encode(), "U1234567.csv", accept=True)
    assert pv["new_operations"] == 1 and pv["soft_duplicates"] == 0


def test_broker_check_flags_bad_price_and_zero_op_reimport_saves_snapshot(client):
    from app.db import SessionLocal
    from app.models import Instrument

    do_import(client, xtb_file(), XTB_NAME)
    seed_market()
    d = client.get("/api/portfolio/broker-check").json()
    acc = d["accounts"][0]
    assert acc["snapshot"]["as_of"] == "2026-12-01"
    rows = {r["broker_symbol"]: r for r in acc["rows"]}
    assert rows["AAPL.US"]["quantity_broker"] == 10 and rows["AAPL.US"]["price_broker"] == 190
    assert rows["AAPL.US"]["quantity_app"] == pytest.approx(10)
    # zły symbol Yahoo → cena aplikacji odbiega od brokera
    db = SessionLocal()
    i = db.query(Instrument).filter_by(yahoo_symbol="CDR.WA").one()
    i.manual_price, i.yahoo_symbol = 60.0, None
    db.commit()
    db.close()
    d = client.get("/api/portfolio/broker-check").json()
    cdr = next(r for r in d["accounts"][0]["rows"] if r["broker_symbol"] == "CDR.PL")
    assert "cena" in cdr["flags"]
    # ponowny import bez nowych operacji zapisuje sam stan brokera
    pv, r = do_import(client, xtb_file(), XTB_NAME)
    assert pv["new_operations"] == 0 and r.status_code == 200
    assert r.json()["batches"][0]["summary"]["broker_snapshot"]
