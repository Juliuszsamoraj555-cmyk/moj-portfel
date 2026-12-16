"""Import operacji: parsowanie → podgląd (duplikaty, uzgodnienie) → zatwierdzenie."""
from __future__ import annotations

import json
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..importers import ibkr, xtb
from ..importers.base import ParsedOp, ParseResult, fingerprint_ops
from ..models import Account, AssetType, ImportBatch, Instrument, InstrumentAlias, Transaction, TxType
from .symbols import ibkr_to_yahoo, xtb_cfd_to_yahoo, xtb_to_yahoo

PENDING_TTL = 3600
_pending: dict[str, tuple[float, list[tuple[ParseResult, str]]]] = {}

MAX_FILES = 50
MAX_UNZIPPED = 60 * 1024 * 1024
SUPPORTED = (".xlsx", ".xlsm", ".csv", ".txt")


def expand_upload(content: bytes, filename: str) -> tuple[list[tuple[str, bytes]], list[str]]:
    """Plik → lista (nazwa, zawartość). Archiwum ZIP (np. eksport XTB z kilkoma kontami) jest rozpakowywane w pamięci.

    Zwraca też listę pominiętych elementów archiwum (z powodem)."""
    if not (filename.lower().endswith(".zip") or content[:4] == b"PK\x03\x04" and not filename.lower().endswith((".xlsx", ".xlsm"))):
        return [(filename, content)], []
    import io
    import zipfile

    out, skipped, total = [], [], 0
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        return [], [f"{filename}: uszkodzone archiwum ZIP"]
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        base = name.rsplit("/", 1)[-1]
        if info.is_dir() or not base or base.startswith((".", "~$")) or "__MACOSX" in name:
            continue
        if not base.lower().endswith(SUPPORTED):
            skipped.append(f"{name}: pominięty (nieobsługiwany typ pliku)")
            continue
        total += info.file_size
        if total > MAX_UNZIPPED or len(out) >= MAX_FILES:
            skipped.append(f"{name}: pominięty (archiwum za duże)")
            continue
        out.append((base, zf.read(info)))
    return out, skipped


def detect_and_parse(content: bytes, filename: str, broker: str | None = None) -> ParseResult:
    name = filename.lower()
    if broker == "XTB" or (broker is None and name.endswith((".xlsx", ".xlsm"))):
        res = xtb.parse(content, filename)
    elif broker == "IBKR" or (broker is None and name.endswith((".csv", ".txt"))):
        res = ibkr.parse(content, filename)
    else:
        res = ParseResult(broker=broker or "?")
        res.error("plik", "Nieznany format pliku – oczekiwano xlsx (XTB) lub csv (IBKR Activity Statement)")
        return res
    fingerprint_ops(res.ops)
    return res


# ---------------------------------------------------------------- dopasowanie kont i instrumentów


def find_account(db: Session, broker: str, number: str, currency: str) -> Account | None:
    return db.scalar(
        select(Account).where(Account.broker == broker, Account.external_number == number, Account.currency == currency)
    )


@dataclass
class InstrumentProposal:
    symbol: str
    instrument_id: int | None
    yahoo_symbol: str | None
    currency: str | None
    asset_type: str
    isin: str | None
    name: str | None
    exchange: str | None
    multiplier: float = 1.0


def resolve_instrument(db: Session, broker: str, symbol: str, meta: dict, fallback_ccy: str) -> InstrumentProposal:
    alias = db.scalar(select(InstrumentAlias).where(InstrumentAlias.source == broker, InstrumentAlias.symbol == symbol))
    isin = meta.get("isin")
    asset_type = meta.get("asset_type") or AssetType.STOCK
    is_cfd = asset_type == AssetType.CFD
    if broker == "XTB":
        ticker = meta.get("ticker") or symbol.split("#")[0]
        if is_cfd:
            ysym, ccy = xtb_cfd_to_yahoo(ticker), None
        else:
            ysym, ccy = xtb_to_yahoo(ticker)
    else:
        ysym, ccy = ibkr_to_yahoo(symbol, meta.get("exchange")), meta.get("currency")
    ccy = meta.get("currency") or ccy or fallback_ccy
    inst = None
    if alias:
        inst = db.get(Instrument, alias.instrument_id)
    if inst is None and isin and not is_cfd:
        inst = db.scalar(select(Instrument).where(Instrument.isin == isin, Instrument.asset_type != AssetType.CFD))
    if inst is None and ysym and not is_cfd:
        # ten sam papier u różnych brokerów (np. MSFT.US w XTB i MSFT w IBKR) – ale nigdy CFD z akcją
        inst = db.scalar(select(Instrument).where(Instrument.yahoo_symbol == ysym, Instrument.asset_type != AssetType.CFD))
    if inst is not None:
        return InstrumentProposal(symbol, inst.id, inst.yahoo_symbol, inst.currency, inst.asset_type, inst.isin, inst.name,
                                  inst.exchange, inst.multiplier)
    return InstrumentProposal(symbol, None, ysym, ccy, asset_type, isin, meta.get("name"), meta.get("exchange"),
                              meta.get("multiplier") or 1.0)


def _proposals(db: Session, res: ParseResult) -> dict[str, InstrumentProposal]:
    symbols = {o.symbol for o in res.ops if o.symbol} | set(res.instruments)
    for snap in res.snapshots.values():
        symbols |= set(snap.positions)
    acc_ccy = next(iter(res.accounts.values())).currency if res.accounts else "USD"
    out = {}
    for s in sorted(symbols):
        meta = dict(res.instruments.get(s, {}))
        if not meta.get("isin"):
            meta["isin"] = next((o.isin for o in res.ops if o.symbol == s and o.isin), None)
        if not meta.get("currency"):
            meta["currency"] = next((o.instrument_currency for o in res.ops if o.symbol == s and o.instrument_currency), None)
        out[s] = resolve_instrument(db, res.broker, s, meta, acc_ccy)
    return out


# ---------------------------------------------------------------- podgląd


def _existing_fingerprints(db: Session, account_id: int) -> set[str]:
    return set(db.scalars(select(Transaction.fingerprint).where(Transaction.account_id == account_id)))


def split_new_ops(db: Session, acc: Account | None, ops: list[ParsedOp], proposals: dict) -> tuple[list[ParsedOp], int, list[ParsedOp]]:
    """Dzieli operacje pliku na: nowe, duplikaty dokładne (ten sam odcisk) i duplikaty rozpoznane po treści.

    Duplikat po treści: w bazie jest operacja na tym samym koncie z tym samym typem, dniem (i godziną, jeśli obie ją
    mają), instrumentem, walutą, ilością i kwotą (±0,01). Łapie to ten sam wyciąg zapisany innym formatem liczb
    (np. IBKR: „180” vs „180.00”, prowizja z inną liczbą cyfr) – wcześniej taka operacja wchodziła drugi raz.
    Parowanie 1:1, więc dwie identyczne transakcje w pliku nie zjedzą się z jedną w bazie."""
    if acc is None:
        return list(ops), 0, []
    existing_fp = _existing_fingerprints(db, acc.id)
    pool = defaultdict(list)
    for t in db.scalars(select(Transaction).where(Transaction.account_id == acc.id)):
        pool[(t.type, t.date, t.currency, t.instrument_id)].append(t)
    used: set[int] = set()
    fresh, soft = [], []
    exact = 0
    for o in ops:
        if o.fingerprint in existing_fp:
            exact += 1
            continue
        p = proposals.get(o.symbol) if o.symbol else None
        if o.symbol and (p is None or p.instrument_id is None):
            fresh.append(o)  # nowy instrument – na pewno nowa operacja
            continue
        iid = p.instrument_id if p else None
        match = None
        for t in pool.get((o.type, o.date, o.currency, iid), []):
            if t.id in used or abs((t.amount or 0) - o.amount) > 0.01 + 1e-9:
                continue
            if (t.quantity is None) != (o.quantity is None):
                continue
            if t.quantity is not None and abs(abs(t.quantity) - abs(o.quantity)) > 1e-6:
                continue
            if t.time and o.time and abs((t.time - o.time.replace(tzinfo=None)).total_seconds()) > 2:
                continue
            match = t
            break
        if match is not None:
            used.add(match.id)
            soft.append(o)
        else:
            fresh.append(o)
    return fresh, exact, soft


def reconcile(db: Session, res: ParseResult, new_ops: list[ParsedOp], proposals: dict[str, InstrumentProposal]) -> dict:
    """Porównuje stan wyliczony (baza + nowe operacje) ze stanem z raportu brokera."""
    report = {}
    for key, snap in res.snapshots.items():
        acc_ref = res.accounts[key]
        acc = find_account(db, acc_ref.broker, acc_ref.number, acc_ref.currency)
        qty: dict[str, float] = defaultdict(float)
        cash: dict[str, float] = defaultdict(float)
        cfd_open: dict[str, tuple[str, float]] = {}

        def inst_key(symbol: str | None, iid: int | None) -> str:
            if iid is not None:
                return f"id:{iid}"
            p = proposals.get(symbol or "")
            if p and p.instrument_id:
                return f"id:{p.instrument_id}"
            return f"sym:{p.yahoo_symbol if p and p.yahoo_symbol else symbol}"

        def add(typ, k, q, amount, ccy, d, gid):
            if snap.as_of and d > snap.as_of:
                return
            cash[ccy] += amount or 0.0
            if typ in (TxType.BUY, TxType.SECURITY_IN):
                qty[k] += abs(q or 0)
            elif typ in (TxType.SELL, TxType.SECURITY_OUT):
                qty[k] -= abs(q or 0)
            elif typ == TxType.CORPORATE_ACTION:
                qty[k] += q or 0
            elif typ == TxType.CFD_OPEN:
                cfd_open[gid] = (k, q or 0)
            elif typ == TxType.CFD_CLOSE:
                cfd_open.pop(gid, None)

        if acc:
            for t in db.scalars(select(Transaction).where(Transaction.account_id == acc.id)):
                add(t.type, inst_key(None, t.instrument_id), t.quantity, t.amount, t.currency, t.date, t.group_id)
        for o in new_ops:
            if o.account_key == key:
                add(o.type, inst_key(o.symbol, None), o.quantity, o.amount, o.currency, o.date, o.group_id)
        for k, q in cfd_open.values():
            qty[k] += q

        rows = []
        expected_keys = {inst_key(s, None): s for s in snap.positions}
        for k in set(qty) | set(expected_keys):
            expected = sum(q for s, q in snap.positions.items() if inst_key(s, None) == k)
            computed = qty.get(k, 0.0)
            if abs(expected) < 1e-9 and abs(computed) < 1e-9:
                continue
            label = expected_keys.get(k) or next(
                (p.symbol for p in proposals.values() if inst_key(p.symbol, None) == k), k
            )
            if k.startswith("id:") and label == k:
                inst = db.get(Instrument, int(k[3:]))
                label = inst.symbol if inst else k
            rows.append({"symbol": label, "expected": expected, "computed": computed,
                         "ok": abs(expected - computed) <= 1e-6 * max(1, abs(expected)) + 1e-6})
        cash_rows = []
        for ccy, exp in snap.cash.items():
            comp = cash.get(ccy, 0.0)
            cash_rows.append({"currency": ccy, "expected": exp, "computed": comp, "ok": abs(exp - comp) <= 0.01 + 1e-6 * abs(exp)})
        report[key] = {
            "as_of": snap.as_of.isoformat() if snap.as_of else None,
            "positions": sorted(rows, key=lambda r: (r["ok"], r["symbol"])),
            "cash": cash_rows,
            "ok": all(r["ok"] for r in rows) and all(r["ok"] for r in cash_rows),
            "checked": bool(snap.positions or snap.cash),
        }
    return report


def preview_many(db: Session, items: list[tuple[ParseResult, str]], skipped: list[str] | None = None) -> dict:
    token = uuid.uuid4().hex
    now = time.time()
    for k in [k for k, v in _pending.items() if now - v[0] > PENDING_TTL]:
        _pending.pop(k, None)
    _pending[token] = (now, items)
    files = [{**build_preview(db, res, token), "filename": name} for res, name in items]
    return {
        "token": token,
        "files": files,
        "skipped": skipped or [],
        "total_operations": sum(f["total_operations"] for f in files),
        "new_operations": sum(f["new_operations"] for f in files),
        "duplicates": sum(f["duplicates"] for f in files),
        "has_issues": any(f["errors"] or not f["reconciliation_ok"] for f in files),
    }


def build_preview(db: Session, res: ParseResult, token: str) -> dict:
    proposals = _proposals(db, res)
    accounts = []
    duplicates = 0
    new_ops: list[ParsedOp] = []
    soft_dups: list[ParsedOp] = []
    for key, ref in res.accounts.items():
        acc = find_account(db, ref.broker, ref.number, ref.currency)
        ops = [o for o in res.ops if o.account_key == key]
        fresh, _exact, soft = split_new_ops(db, acc, ops, proposals)
        duplicates += len(ops) - len(fresh)
        soft_dups.extend(soft)
        new_ops.extend(fresh)
        accounts.append({
            "key": key, "broker": ref.broker, "number": ref.number, "currency": ref.currency,
            "existing_id": acc.id if acc else None, "existing_name": acc.name if acc else None,
            "account_type": acc.account_type if acc else "STANDARD", "operations": len(ops), "new_operations": len(fresh),
        })
    counts: dict[str, int] = defaultdict(int)
    for o in new_ops:
        counts[o.type] += 1
    recon = reconcile(db, res, new_ops, proposals)
    return {
        "token": token,
        "broker": res.broker,
        "period": [d.isoformat() if d else None for d in res.period],
        "accounts": accounts,
        "total_operations": len(res.ops),
        "new_operations": len(new_ops),
        "duplicates": duplicates,
        "counts": dict(counts),
        "errors": res.errors,
        "warnings": res.warnings + ([
            f"{len(soft_dups)} operacji rozpoznano jako już zaimportowane mimo innego zapisu w pliku – zostaną pominięte "
            f"(np. {soft_dups[0].date} {soft_dups[0].description or soft_dups[0].type})"
        ] if soft_dups else []),
        "soft_duplicates": len(soft_dups),
        "instruments": [
            {**p.__dict__, "new": p.instrument_id is None} for p in proposals.values()
        ],
        "reconciliation": recon,
        "reconciliation_ok": all(r["ok"] for r in recon.values()),
        "operations": [o.as_dict() for o in sorted(new_ops, key=lambda o: (o.date, o.time or o.date))][:2000],
    }


# ---------------------------------------------------------------- zatwierdzenie


def commit(db: Session, token: str, account_types: dict[str, str], accept_issues: bool) -> list[ImportBatch]:
    """Zatwierdza wszystkie pliki z podglądu w jednej transakcji bazy (wszystko albo nic)."""
    item = _pending.get(token)
    if not item:
        raise ValueError("Podgląd wygasł – wgraj plik ponownie")
    _, items = item
    previews = [build_preview(db, res, token) for res, _ in items]
    issues = [bool(res.errors) or not pv["reconciliation_ok"] for (res, _), pv in zip(items, previews)]
    if any(issues) and not accept_issues:
        raise ValueError("Import ma błędy lub niezgodności uzgodnienia – zaakceptuj je świadomie, aby kontynuować")
    try:
        batches = [_commit_one(db, res, name, account_types, has_issues)
                   for (res, name), has_issues in zip(items, issues)]
        db.commit()
    except Exception:
        db.rollback()
        raise
    _pending.pop(token, None)
    return batches


def _commit_one(db: Session, res: ParseResult, filename: str, account_types: dict[str, str], has_issues: bool) -> ImportBatch:
    pv = build_preview(db, res, "")
    batch = ImportBatch(broker=res.broker, filename=filename, status="DO_WYJASNIENIA" if has_issues else "OK", summary="{}")
    db.add(batch)
    db.flush()

    accounts: dict[str, Account] = {}
    for key, ref in res.accounts.items():
        acc = find_account(db, ref.broker, ref.number, ref.currency)
        if acc is None:
            acc_type = account_types.get(key, "STANDARD")
            label = {"IKE": " IKE", "IKZE": " IKZE"}.get(acc_type, "")
            acc = Account(name=f"{ref.broker}{label} {ref.currency} {ref.number}", broker=ref.broker,
                          account_type=acc_type, currency=ref.currency, external_number=ref.number)
            db.add(acc)
            db.flush()
        accounts[key] = acc

    instruments: dict[str, int] = {}
    for sym, p in _proposals(db, res).items():
        iid = p.instrument_id
        if iid is None:
            display = _display_symbol(res.broker, sym) if p.asset_type == AssetType.CFD else (p.yahoo_symbol or _display_symbol(res.broker, sym))
            inst = Instrument(symbol=display, name=p.name, isin=p.isin, asset_type=p.asset_type,
                              currency=p.currency or "USD", exchange=p.exchange, yahoo_symbol=p.yahoo_symbol,
                              multiplier=p.multiplier or 1.0)
            db.add(inst)
            db.flush()
            iid = inst.id
        if not db.scalar(select(InstrumentAlias).where(InstrumentAlias.source == res.broker, InstrumentAlias.symbol == sym)):
            db.add(InstrumentAlias(source=res.broker, symbol=sym, instrument_id=iid))
            db.flush()
        instruments[sym] = iid

    inserted = 0
    props = _proposals(db, res)
    for key, acc in accounts.items():
        fresh, _exact, _soft = split_new_ops(db, acc, [o for o in res.ops if o.account_key == key], props)
        existing = _existing_fingerprints(db, acc.id)
        for o in fresh:
            if o.fingerprint in existing:
                continue
            existing.add(o.fingerprint)
            db.add(Transaction(
                account_id=acc.id, instrument_id=instruments.get(o.symbol) if o.symbol else None, type=o.type,
                date=o.date, time=o.time, quantity=o.quantity, price=o.price, amount=o.amount, currency=o.currency,
                commission=o.commission, cost_basis=o.cost_basis, group_id=o.group_id, external_id=o.external_id,
                fingerprint=o.fingerprint, import_batch_id=batch.id, source=res.broker, description=o.description,
            ))
            inserted += 1
    db.flush()
    batch.summary = json.dumps({
        "period": pv["period"], "inserted": inserted, "duplicates": pv["duplicates"], "counts": pv["counts"],
        "errors": res.errors, "warnings": res.warnings, "reconciliation": pv["reconciliation"],
        "accounts": [a.id for a in accounts.values()],
        "broker_snapshot": {
            str(accounts[k].id): {
                "as_of": snap.as_of.isoformat() if snap.as_of else None, "broker": res.broker,
                "positions": {sym: {"quantity": q, "price": snap.prices.get(sym), "value": snap.values.get(sym),
                                    "value_currency": snap.value_currency.get(sym)} for sym, q in snap.positions.items()},
                "cash": snap.cash, "total_value": snap.total_value,
            }
            for k, snap in res.snapshots.items() if k in accounts
        },
    }, ensure_ascii=False)
    return batch


def _display_symbol(broker: str, sym: str) -> str:
    if sym.endswith("#CFD"):
        return sym[:-4] + " (CFD)"
    return sym
