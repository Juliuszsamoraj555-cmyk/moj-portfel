from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .. import auth, config
from ..db import get_db
from ..models import (
    Account, AssetType, ImportBatch, Instrument, InstrumentAlias, MarketMeta, Transaction, TxType,
)
from ..services import importer, marketdata, markets, portfolio
from ..services.engine import MissingDataError
from ..services.settings import benchmark_catalog, get_setting, public_settings, set_setting

public = APIRouter(prefix="/api")
api = APIRouter(prefix="/api", dependencies=[Depends(auth.require_auth)])


# ---------------------------------------------------------------- autoryzacja


class PasswordIn(BaseModel):
    password: str


class ChangePasswordIn(BaseModel):
    old: str
    new: str


@public.get("/auth/status")
def auth_status(request: Request, db: Session = Depends(get_db)):
    return {"configured": auth.is_configured(db), "authenticated": bool(request.session.get("auth"))}


@public.post("/auth/setup")
def auth_setup(body: PasswordIn, request: Request, db: Session = Depends(get_db)):
    auth.setup_password(db, body.password)
    auth.login(db, request, body.password)
    return {"ok": True}


@public.post("/auth/login")
def auth_login(body: PasswordIn, request: Request, db: Session = Depends(get_db)):
    auth.login(db, request, body.password)
    return {"ok": True}


@public.post("/auth/logout")
def auth_logout(request: Request):
    request.session.clear()
    return {"ok": True}


@api.post("/auth/change-password")
def auth_change(body: ChangePasswordIn, db: Session = Depends(get_db)):
    auth.change_password(db, body.old, body.new)
    return {"ok": True}


# ---------------------------------------------------------------- portfel


def _ctx(db: Session, currency: str | None, accounts: str | None, inc: str | None, end: date | None = None,
         fx_constant: bool = False):
    include = json.loads(inc) if inc else None
    ids = [int(x) for x in accounts.split(",") if x] if accounts else None
    if currency and currency not in config.SUPPORTED_DISPLAY_CURRENCIES:
        raise HTTPException(400, "Nieobsługiwana waluta prezentacji")
    marketdata.maybe_refresh_async()
    return portfolio.Ctx(db, currency, ids, include, end, fx_constant)


def _guard(fn):
    try:
        return fn()
    except MissingDataError as exc:
        raise HTTPException(409, f"{exc}. Odśwież dane rynkowe (Ustawienia → Odśwież).") from exc


@api.get("/portfolio/summary")
def p_summary(period: str = "MAX", start: date | None = None, end: date | None = None, currency: str | None = None,
              accounts: str | None = None, include: str | None = None, db: Session = Depends(get_db)):
    ctx = _ctx(db, currency, accounts, include)
    return _guard(lambda: portfolio.summary(ctx, period, start, end))


@api.get("/portfolio/chart")
def p_chart(start: date | None = None, end: date | None = None, currency: str | None = None, accounts: str | None = None,
            include: str | None = None, db: Session = Depends(get_db)):
    ctx = _ctx(db, currency, accounts, include)
    return _guard(lambda: portfolio.chart(ctx, start, end))


@api.get("/portfolio/positions")
def p_positions(currency: str | None = None, accounts: str | None = None, include: str | None = None,
                db: Session = Depends(get_db)):
    ctx = _ctx(db, currency, accounts, include)
    return _guard(lambda: portfolio.positions(ctx))


@api.get("/portfolio/closed")
def p_closed(currency: str | None = None, accounts: str | None = None, include: str | None = None,
             db: Session = Depends(get_db)):
    ctx = _ctx(db, currency, accounts, include)
    return _guard(lambda: portfolio.closed(ctx))


@api.get("/portfolio/dividends")
def p_dividends(currency: str | None = None, accounts: str | None = None, db: Session = Depends(get_db)):
    ctx = _ctx(db, currency, accounts, None)
    return _guard(lambda: portfolio.dividends(ctx))


@api.get("/portfolio/structure")
def p_structure(currency: str | None = None, accounts: str | None = None, include: str | None = None,
                db: Session = Depends(get_db)):
    ctx = _ctx(db, currency, accounts, include)
    return _guard(lambda: portfolio.structure(ctx))


@api.get("/tax")
def p_tax(year: int | None = None, losses: bool = True, db: Session = Depends(get_db)):
    """Szacunek podatku od zysków kapitałowych (PIT-38) za dany rok."""
    from ..services import tax

    return _guard(lambda: tax.compute(db, year or date.today().year, use_losses=losses))


@api.get("/portfolio/broker-check")
def p_broker_check(db: Session = Depends(get_db)):
    """Kontrola z brokerem: pozycje, ceny i gotówka aplikacji vs ostatni raport brokera z importu."""
    return _guard(lambda: portfolio.broker_check(db))


@api.get("/portfolio/analysis")
def p_analysis(start: date | None = None, end: date | None = None, period: str | None = None, currency: str | None = None,
               accounts: str | None = None, include: str | None = None, benchmarks: str | None = None,
               method: str | None = None, fx: str | None = None, db: Session = Depends(get_db)):
    ctx = _ctx(db, currency, accounts, include, fx_constant=(fx == "constant"))
    bench = [b for b in (benchmarks or "").split(",") if b] or get_setting(db, "benchmarks")
    marketdata.ensure_symbols_async(db, bench)

    def run():
        s = start
        if period and not start and ctx.val is not None:
            last = ctx.val.idx[-1].date()
            s = portfolio.period_start(period, end or last, ctx.val.idx[0].date())
        return portfolio.analysis(ctx, s, end, bench, method or get_setting(db, "default_return_method") or "mwr")

    return _guard(run)


# ---------------------------------------------------------------- konta


class AccountIn(BaseModel):
    name: str
    broker: str = "MANUAL"
    account_type: str = "STANDARD"
    currency: str
    external_number: str | None = None


def _account_dict(a: Account, n: int = 0):
    return {"id": a.id, "name": a.name, "broker": a.broker, "account_type": a.account_type, "currency": a.currency,
            "external_number": a.external_number, "transactions": n}


@api.get("/accounts")
def list_accounts(db: Session = Depends(get_db)):
    counts = dict(db.execute(select(Transaction.account_id, func.count()).group_by(Transaction.account_id)).all())
    return [_account_dict(a, counts.get(a.id, 0)) for a in db.scalars(select(Account).order_by(Account.name))]


@api.post("/accounts")
def create_account(body: AccountIn, db: Session = Depends(get_db)):
    a = Account(**body.model_dump())
    a.currency = a.currency.upper()
    db.add(a)
    db.commit()
    return _account_dict(a)


@api.put("/accounts/{account_id}")
def update_account(account_id: int, body: AccountIn, db: Session = Depends(get_db)):
    a = db.get(Account, account_id) or _404()
    a.name, a.account_type = body.name, body.account_type
    db.commit()
    return _account_dict(a)


@api.delete("/accounts/{account_id}")
def delete_account(account_id: int, db: Session = Depends(get_db)):
    a = db.get(Account, account_id) or _404()
    db.execute(delete(Transaction).where(Transaction.account_id == account_id))
    db.delete(a)
    db.commit()
    return {"ok": True}


def _404():
    raise HTTPException(404, "Nie znaleziono")


# ---------------------------------------------------------------- instrumenty


class InstrumentIn(BaseModel):
    symbol: str
    name: str | None = None
    isin: str | None = None
    asset_type: str = AssetType.STOCK
    currency: str
    exchange: str | None = None
    yahoo_symbol: str | None = None
    country: str | None = None
    sector: str | None = None
    multiplier: float = 1.0
    manual_price: float | None = None
    manual_price_date: date | None = None


def _inst_dict(i: Instrument, meta: MarketMeta | None = None, aliases=None):
    return {
        "id": i.id, "symbol": i.symbol, "name": i.name, "isin": i.isin, "asset_type": i.asset_type,
        "currency": i.currency, "exchange": i.exchange, "yahoo_symbol": i.yahoo_symbol, "country": i.country,
        "sector": i.sector, "multiplier": i.multiplier, "manual_price": i.manual_price,
        "manual_price_date": i.manual_price_date.isoformat() if i.manual_price_date else None,
        "aliases": aliases or [],
        "market": {
            "currency": meta.currency, "last_price": meta.last_price, "last_time": meta.last_time.isoformat() if meta.last_time else None,
            "history_start": meta.history_start.isoformat() if meta.history_start else None, "error": meta.error,
            "name": meta.name, "type": meta.instrument_type,
        } if meta else None,
    }


@api.get("/instruments")
def list_instruments(db: Session = Depends(get_db)):
    metas = {m.symbol: m for m in db.scalars(select(MarketMeta))}
    aliases: dict[int, list] = {}
    for a in db.scalars(select(InstrumentAlias)):
        aliases.setdefault(a.instrument_id, []).append(f"{a.source}:{a.symbol}")
    return [_inst_dict(i, metas.get(i.yahoo_symbol or ""), aliases.get(i.id)) for i in db.scalars(select(Instrument).order_by(Instrument.symbol))]


@api.post("/instruments")
def create_instrument(body: InstrumentIn, db: Session = Depends(get_db)):
    i = Instrument(**body.model_dump())
    db.add(i)
    db.commit()
    return _inst_dict(i)


@api.put("/instruments/{iid}")
def update_instrument(iid: int, body: InstrumentIn, db: Session = Depends(get_db)):
    i = db.get(Instrument, iid) or _404()
    for k, v in body.model_dump().items():
        setattr(i, k, v)
    db.commit()
    return _inst_dict(i)


@api.post("/instruments/{iid}/merge/{target_id}")
def merge_instrument(iid: int, target_id: int, db: Session = Depends(get_db)):
    """Scala dwa instrumenty (np. ten sam papier z XTB i IBKR) – operacje i aliasy przechodzą na docelowy."""
    src, dst = db.get(Instrument, iid) or _404(), db.get(Instrument, target_id) or _404()
    for t in db.scalars(select(Transaction).where(Transaction.instrument_id == src.id)):
        t.instrument_id = dst.id
    for a in db.scalars(select(InstrumentAlias).where(InstrumentAlias.instrument_id == src.id)):
        a.instrument_id = dst.id
    db.delete(src)
    db.commit()
    return {"ok": True}


@api.get("/market/search")
def market_search(q: str):
    try:
        from ..services.providers import yahoo

        return yahoo().search(q)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"Yahoo niedostępne: {exc}") from exc


@api.post("/market/check/{symbol}")
def market_check(symbol: str, db: Session = Depends(get_db)):
    try:
        return {"ok": True, "symbol": symbol, **marketdata.check_symbol(db, symbol)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "symbol": symbol, "error": str(exc)[:300]}


@api.post("/market/refresh")
def market_refresh(db: Session = Depends(get_db)):
    return marketdata.refresh_all(db)


@api.get("/market/status")
def market_status(db: Session = Depends(get_db)):
    metas = db.scalars(select(MarketMeta)).all()
    metas_by = {m.symbol: m for m in metas}
    plan = marketdata.build_plan(db)
    return {
        "last_refresh": get_setting(db, "last_refresh"),
        "refresh_minutes": config.QUOTE_REFRESH_MINUTES,
        "provider": config.MARKET_DATA_PROVIDER,
        "symbols": len(metas),
        "errors": [{"symbol": m.symbol, "error": m.error} for m in metas
                   if m.error and not plan.tracked.get(m.symbol, "historia").startswith("historia")],
        "stats": get_setting(db, "market_stats"),
        "stooq_key": bool(config.STOOQ_API_KEY),
        "tracked": [
            {"symbol": sym, "reason": reason, "exchange": markets.exchange_for(sym).name,
             "open": markets.is_open(markets.exchange_for(sym)),
             "source": metas_by.get(sym).source if metas_by.get(sym) else None,
             "last_price": metas_by.get(sym).last_price if metas_by.get(sym) else None,
             "last_time": metas_by.get(sym).last_time.isoformat() if metas_by.get(sym) and metas_by.get(sym).last_time else None}
            for sym, reason in sorted(plan.tracked.items())
        ],
    }


# ---------------------------------------------------------------- operacje


class TransactionIn(BaseModel):
    account_id: int
    instrument_id: int | None = None
    type: str
    date: date
    quantity: float | None = None
    price: float | None = None
    amount: float = 0.0
    currency: str
    commission: float | None = None
    cost_basis: float | None = None
    group_id: str | None = None
    note: str | None = None
    description: str | None = None


def _tx_dict(t: Transaction):
    return {
        "id": t.id, "account_id": t.account_id, "account": t.account.name if t.account else None,
        "instrument_id": t.instrument_id, "symbol": t.instrument.symbol if t.instrument else None, "type": t.type,
        "date": t.date.isoformat(), "time": t.time.isoformat() if t.time else None, "quantity": t.quantity, "price": t.price,
        "amount": t.amount, "currency": t.currency, "commission": t.commission, "cost_basis": t.cost_basis,
        "group_id": t.group_id, "source": t.source, "import_batch_id": t.import_batch_id, "description": t.description,
        "note": t.note,
    }


def _validate_tx(body: TransactionIn, db: Session):
    if body.type not in TxType.ALL:
        raise HTTPException(400, f"Nieznany typ operacji {body.type}")
    if not db.get(Account, body.account_id):
        raise HTTPException(400, "Nieznane konto")
    if body.type in TxType.POSITION_TYPES | {TxType.CFD_OPEN, TxType.CFD_CLOSE} and not body.instrument_id:
        raise HTTPException(400, "Operacja wymaga instrumentu")
    if body.type in (TxType.BUY, TxType.SELL) and not body.quantity:
        raise HTTPException(400, "Kupno/sprzedaż wymaga ilości")
    if body.type == TxType.BUY and body.amount > 0:
        raise HTTPException(400, "Kupno powinno mieć ujemną kwotę (wypływ gotówki)")
    if body.type == TxType.SELL and body.amount < 0:
        raise HTTPException(400, "Sprzedaż powinna mieć dodatnią kwotę (wpływ gotówki)")


@api.get("/transactions")
def list_transactions(account_id: int | None = None, instrument_id: int | None = None, type: str | None = None,
                      start: date | None = None, end: date | None = None, import_batch_id: int | None = None,
                      limit: int = Query(500, le=5000), offset: int = 0, db: Session = Depends(get_db)):
    q = select(Transaction)
    if account_id:
        q = q.where(Transaction.account_id == account_id)
    if instrument_id:
        q = q.where(Transaction.instrument_id == instrument_id)
    if type:
        q = q.where(Transaction.type.in_(type.split(",")))
    if start:
        q = q.where(Transaction.date >= start)
    if end:
        q = q.where(Transaction.date <= end)
    if import_batch_id:
        q = q.where(Transaction.import_batch_id == import_batch_id)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(Transaction.date.desc(), Transaction.time.desc(), Transaction.id.desc()).limit(limit).offset(offset))
    return {"total": total, "rows": [_tx_dict(t) for t in rows]}


@api.post("/transactions")
def create_transaction(body: TransactionIn, db: Session = Depends(get_db)):
    _validate_tx(body, db)
    data = body.model_dump()
    fp = hashlib.sha256(f"manual|{uuid.uuid4().hex}".encode()).hexdigest()[:40]
    t = Transaction(**data, fingerprint=fp, source="MANUAL")
    db.add(t)
    db.commit()
    return _tx_dict(t)


@api.put("/transactions/{tid}")
def update_transaction(tid: int, body: TransactionIn, db: Session = Depends(get_db)):
    _validate_tx(body, db)
    t = db.get(Transaction, tid) or _404()
    for k, v in body.model_dump().items():
        setattr(t, k, v)
    db.commit()
    return _tx_dict(t)


@api.delete("/transactions/{tid}")
def delete_transaction(tid: int, db: Session = Depends(get_db)):
    t = db.get(Transaction, tid) or _404()
    db.delete(t)
    db.commit()
    return {"ok": True}


@api.get("/meta")
def meta(db: Session = Depends(get_db)):
    return {
        "transaction_types": TxType.ALL,
        "asset_types": AssetType.ALL,
        "currencies": config.SUPPORTED_DISPLAY_CURRENCIES,
        "benchmarks": benchmark_catalog(db),
        "periods": portfolio.PERIODS,
    }


# ---------------------------------------------------------------- import


@api.post("/imports/preview")
async def import_preview(files: list[UploadFile] = File(...), broker: str | None = Form(None), db: Session = Depends(get_db)):
    """Jeden lub wiele plików naraz; archiwum ZIP (np. eksport XTB z kilku kont) jest rozpakowywane automatycznie."""
    items, skipped, size = [], [], 0
    for f in files:
        content = await f.read()
        size += len(content)
        if size > 40 * 1024 * 1024:
            raise HTTPException(413, "Pliki za duże (max 40 MB łącznie)")
        parts, skip = importer.expand_upload(content, f.filename or "plik")
        skipped += skip
        for name, data in parts:
            items.append((importer.detect_and_parse(data, name, broker or None), name))
    if not items:
        raise HTTPException(400, "Brak plików do importu (obsługiwane: .xlsx z XTB, .csv z IBKR, archiwum .zip)")
    return importer.preview_many(db, items, skipped)


class CommitIn(BaseModel):
    token: str
    account_types: dict[str, str] = {}
    accept_issues: bool = False


@api.post("/imports/commit")
def import_commit(body: CommitIn, db: Session = Depends(get_db)):
    try:
        batches = importer.commit(db, body.token, body.account_types, body.accept_issues)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    marketdata.maybe_refresh_async()
    return {
        "inserted": sum(json.loads(b.summary).get("inserted", 0) for b in batches),
        "batches": [{"id": b.id, "filename": b.filename, "status": b.status, "summary": json.loads(b.summary)} for b in batches],
    }


@api.get("/imports")
def list_imports(db: Session = Depends(get_db)):
    counts = dict(db.execute(select(Transaction.import_batch_id, func.count()).group_by(Transaction.import_batch_id)).all())
    return [
        {"id": b.id, "broker": b.broker, "filename": b.filename, "status": b.status, "created_at": b.created_at.isoformat(),
         "summary": json.loads(b.summary), "transactions": counts.get(b.id, 0)}
        for b in db.scalars(select(ImportBatch).order_by(ImportBatch.id.desc()))
    ]


@api.post("/imports/{bid}/accept")
def accept_import(bid: int, db: Session = Depends(get_db)):
    b = db.get(ImportBatch, bid) or _404()
    b.status = "ZAAKCEPTOWANY"
    db.commit()
    return {"ok": True}


@api.delete("/imports/{bid}")
def rollback_import(bid: int, db: Session = Depends(get_db)):
    b = db.get(ImportBatch, bid) or _404()
    db.execute(delete(Transaction).where(Transaction.import_batch_id == bid))
    db.delete(b)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- ustawienia


@api.get("/settings")
def get_settings(db: Session = Depends(get_db)):
    return public_settings(db)


@api.put("/settings")
def put_settings(body: dict, db: Session = Depends(get_db)):
    allowed = set(public_settings(db))
    for k, v in body.items():
        if k in allowed:
            set_setting(db, k, v)
    db.commit()
    return public_settings(db)
