from datetime import date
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


def xtb_file(balance=2612.21) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "CASH OPERATION HISTORY"
    ws.append([None, "Name and surname", "Account", "Currency", "Balance"])
    ws.append([None, "Jan Testowy", "12345678", "PLN", balance])
    ws.append([])
    ws.append(["ID", "Type", "Time", "Comment", "Symbol", "Amount"])
    rows = [
        (1, "deposit", "02.01.2024 10:00:00", "Deposit", None, 10000),
        (2, "Stock purchase", "03.01.2024 15:30:00", "OPEN BUY 10 @ 150.00", "AAPL.US", -6000),
        (3, "Stock purchase", "04.01.2024 10:00:00", "OPEN BUY 20 @ 100.00", "CDR.PL", -2000),
        (4, "DIVIDENT", "15.02.2024 10:00:00", "AAPL.US USD 0.2400/ SHR", "AAPL.US", 9.6),
        (5, "Withholding tax", "15.02.2024 10:00:00", "AAPL.US USD WHT 15%", "AAPL.US", -1.44),
        (6, "Stock sale", "01.03.2024 10:00:00", "CLOSE BUY 5/20 @ 120.00", "CDR.PL", 600),
        (7, "Free-funds Interest", "01.03.2024 12:00:00", "Interest", None, 5),
        (8, "Free-funds Interest Tax", "01.03.2024 12:00:00", "Interest tax", None, -0.95),
    ]
    for r in rows:
        ws.append(list(r))
    ws2 = wb.create_sheet("OPEN POSITION")
    ws2.append([None, "Account", "Currency"])
    ws2.append([None, "12345678", "PLN"])
    ws2.append(["Position", "Symbol", "Type", "Volume", "Open time", "Open price", "Market price"])
    ws2.append([101, "AAPL.US", "BUY", 10, "03.01.2024 15:30:00", 150, 190])
    ws2.append([102, "CDR.PL", "BUY", 15, "04.01.2024 10:00:00", 100, 130])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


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
    r = client.post("/api/imports/preview", files={"file": (name, content)})
    assert r.status_code == 200, r.text
    pv = r.json()
    r = client.post("/api/imports/commit", json={"token": pv["token"], "account_types": account_types or {}, "accept_issues": accept})
    return pv, r


def test_full_flow(client):
    pv, r = do_import(client, xtb_file(), "xtb.xlsx", {"XTB:12345678:PLN": "IKE"})
    assert pv["errors"] == []
    assert pv["new_operations"] == 8
    assert pv["reconciliation_ok"], pv["reconciliation"]
    assert r.status_code == 200 and r.json()["status"] == "OK"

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
    pv3, _ = do_import(client, xtb_file(), "xtb.xlsx")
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
    pv, r = do_import(client, xtb_file(balance=9999), "xtb.xlsx")
    assert not pv["reconciliation_ok"]
    assert r.status_code == 400
    r = client.post("/api/imports/commit", json={"token": pv["token"], "accept_issues": True})
    assert r.status_code == 200 and r.json()["status"] == "DO_WYJASNIENIA"


def test_unknown_xtb_type_is_error(client):
    wb = Workbook()
    ws = wb.active
    ws.title = "CASH OPERATION HISTORY"
    ws.append(["Account", "Currency"])
    ws.append(["1", "PLN"])
    ws.append(["ID", "Type", "Time", "Comment", "Symbol", "Amount"])
    ws.append([1, "Tajemnicza operacja", "02.01.2024 10:00:00", "", None, 100])
    buf = BytesIO()
    wb.save(buf)
    pv = client.post("/api/imports/preview", files={"file": ("x.xlsx", buf.getvalue())}).json()
    assert pv["errors"] and "Nieznany typ" in pv["errors"][0]["message"]


def test_auth_required(client):
    client.post("/api/auth/logout")
    assert client.get("/api/accounts").status_code == 401
    assert client.post("/api/auth/login", json={"password": "zle"}).status_code == 401
    assert client.post("/api/auth/login", json={"password": "tajnehaslo"}).status_code == 200
    assert client.get("/api/accounts").status_code == 200
