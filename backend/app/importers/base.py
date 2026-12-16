from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime


@dataclass
class AccountRef:
    broker: str
    number: str
    currency: str
    name: str | None = None

    @property
    def key(self) -> str:
        return f"{self.broker}:{self.number}:{self.currency}"


@dataclass
class ParsedOp:
    account_key: str
    type: str
    date: date
    amount: float
    currency: str
    time: datetime | None = None
    symbol: str | None = None
    isin: str | None = None
    name: str | None = None
    instrument_currency: str | None = None
    asset_type: str | None = None
    exchange: str | None = None
    quantity: float | None = None
    price: float | None = None
    commission: float | None = None
    cost_basis: float | None = None
    group_id: str | None = None
    external_id: str | None = None
    description: str | None = None
    row: str | None = None  # odnośnik do źródła (arkusz/wiersz)
    fingerprint: str = ""

    def as_dict(self) -> dict:
        d = asdict(self)
        d["date"] = self.date.isoformat()
        d["time"] = self.time.isoformat() if self.time else None
        return d


@dataclass
class Snapshot:
    """Stan konta wg raportu brokera – do uzgodnienia."""

    as_of: date | None = None
    positions: dict[str, float] = field(default_factory=dict)  # symbol brokera → ilość
    cash: dict[str, float] = field(default_factory=dict)  # waluta → saldo
    prices: dict[str, float] = field(default_factory=dict)  # symbol brokera → cena wg brokera (waluta instrumentu)
    values: dict[str, float] = field(default_factory=dict)  # symbol brokera → wartość wg brokera
    value_currency: dict[str, str] = field(default_factory=dict)  # waluta wartości pozycji
    total_value: float | None = None  # wartość konta wg brokera (pozycje + gotówka) w walucie konta


@dataclass
class ParseResult:
    broker: str
    accounts: dict[str, AccountRef] = field(default_factory=dict)
    ops: list[ParsedOp] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)  # {row, message}
    warnings: list[str] = field(default_factory=list)
    snapshots: dict[str, Snapshot] = field(default_factory=dict)
    instruments: dict[str, dict] = field(default_factory=dict)  # symbol → metadane (isin, exchange, typ, nazwa)
    period: tuple[date | None, date | None] = (None, None)

    def error(self, row: str, message: str):
        self.errors.append({"row": row, "message": message})


def fingerprint_ops(ops: list[ParsedOp]):
    """Odcisk operacji: external_id albo (pola) + numer wystąpienia identycznych wierszy w pliku."""
    seen: dict[str, int] = {}
    for op in ops:
        if op.external_id:
            base = f"ext|{op.external_id}"
        else:
            parts = [
                op.account_key, op.type, op.date.isoformat(), op.time.isoformat() if op.time else "",
                op.symbol or "", f"{op.quantity:.8f}" if op.quantity is not None else "",
                f"{op.amount:.6f}", op.currency, (op.description or "")[:120],
            ]
            base = "|".join(parts)
        n = seen.get(base, 0)
        seen[base] = n + 1
        op.fingerprint = hashlib.sha256(f"{base}|#{n}".encode()).hexdigest()[:40]


_num_clean = re.compile(r"[\s ']")


def to_float(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = _num_clean.sub("", str(v)).strip()
    if s in ("", "-", "--"):
        return None
    if "," in s and "." in s:
        # 1,234.56 (US) albo 1.234,56 (EU)
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


DATE_FORMATS = [
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%d, %H:%M:%S", "%Y-%m-%d,%H:%M:%S", "%Y-%m-%d;%H:%M:%S", "%Y-%m-%d %H:%M",
    "%Y-%m-%d", "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y", "%Y%m%d;%H%M%S", "%Y%m%d", "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y", "%m/%d/%Y", "%Y.%m.%d %H:%M:%S", "%Y.%m.%d",
]


def to_datetime(v) -> datetime | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime.combine(v, datetime.min.time())
    s = str(v).strip()
    if not s:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None
