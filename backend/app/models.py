from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


class TxType:
    """Typy operacji. Kwota (amount) to zawsze ZNAKOWANY wpływ na gotówkę konta w walucie `currency`."""

    DEPOSIT = "DEPOSIT"  # wpłata (przepływ zewnętrzny)
    WITHDRAWAL = "WITHDRAWAL"  # wypłata (przepływ zewnętrzny)
    TRANSFER = "TRANSFER"  # przelew między kontami / subkontami (przepływ zewnętrzny, znak w amount)
    BUY = "BUY"
    SELL = "SELL"
    DIVIDEND = "DIVIDEND"
    WITHHOLDING_TAX = "WITHHOLDING_TAX"  # podatek u źródła (i jego korekty – znak w amount)
    INTEREST = "INTEREST"
    INTEREST_TAX = "INTEREST_TAX"
    FEE = "FEE"  # opłaty, prowizje niezwiązane z transakcją, podatki transakcyjne
    FX = "FX"  # jedna noga przewalutowania (grupowane po group_id)
    CORPORATE_ACTION = "CORPORATE_ACTION"  # zmiana ilości (split, zmiana tickera, fuzja) – znak w quantity
    SECURITY_IN = "SECURITY_IN"  # transfer papierów na konto (przepływ po wartości rynkowej)
    SECURITY_OUT = "SECURITY_OUT"
    CFD_OPEN = "CFD_OPEN"  # otwarcie pozycji CFD (bez wpływu na gotówkę), quantity znakowane (short < 0)
    CFD_CLOSE = "CFD_CLOSE"  # zamknięcie pozycji CFD (bez wpływu na gotówkę)
    CFD_RESULT = "CFD_RESULT"  # zrealizowany wynik CFD (gotówka)
    CFD_SWAP = "CFD_SWAP"  # punkty swapowe / finansowanie CFD (gotówka)
    ADJUSTMENT = "ADJUSTMENT"  # korekta salda (traktowana jako przepływ zewnętrzny)

    ALL = [
        DEPOSIT, WITHDRAWAL, TRANSFER, BUY, SELL, DIVIDEND, WITHHOLDING_TAX, INTEREST, INTEREST_TAX, FEE, FX,
        CORPORATE_ACTION, SECURITY_IN, SECURITY_OUT, CFD_OPEN, CFD_CLOSE, CFD_RESULT, CFD_SWAP, ADJUSTMENT,
    ]
    EXTERNAL_FLOWS = {DEPOSIT, WITHDRAWAL, TRANSFER, ADJUSTMENT}
    POSITION_TYPES = {BUY, SELL, CORPORATE_ACTION, SECURITY_IN, SECURITY_OUT}


class Category:
    """Kategorie wyniku, które można wyłączyć z liczenia stopy zwrotu i zysku."""

    DIVIDENDS = "dividends"
    INTEREST = "interest"
    FEES = "fees"
    CFD = "cfd"

    BY_TYPE = {
        TxType.DIVIDEND: DIVIDENDS,
        TxType.WITHHOLDING_TAX: DIVIDENDS,
        TxType.INTEREST: INTEREST,
        TxType.INTEREST_TAX: INTEREST,
        TxType.FEE: FEES,
        TxType.CFD_RESULT: CFD,
        TxType.CFD_SWAP: CFD,
    }


class AssetType:
    STOCK = "STOCK"
    ETF = "ETF"
    ETN = "ETN"
    ETC = "ETC"
    CFD = "CFD"
    BOND = "BOND"
    OTHER = "OTHER"
    ALL = [STOCK, ETF, ETN, ETC, CFD, BOND, OTHER]


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (UniqueConstraint("broker", "external_number", "currency", name="uq_account_ext"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    broker: Mapped[str] = mapped_column(String(20))  # XTB | IBKR | MANUAL
    account_type: Mapped[str] = mapped_column(String(10), default="STANDARD")  # STANDARD | IKE | IKZE
    currency: Mapped[str] = mapped_column(String(3))
    external_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Instrument(Base):
    __tablename__ = "instruments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(64))
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    isin: Mapped[str | None] = mapped_column(String(12), nullable=True, index=True)
    asset_type: Mapped[str] = mapped_column(String(10), default=AssetType.STOCK)
    currency: Mapped[str] = mapped_column(String(3))
    exchange: Mapped[str | None] = mapped_column(String(32), nullable=True)
    yahoo_symbol: Mapped[str | None] = mapped_column(String(64), nullable=True)
    country: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sector: Mapped[str | None] = mapped_column(String(64), nullable=True)
    multiplier: Mapped[float] = mapped_column(Float, default=1.0)
    manual_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    manual_price_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    yahoo_verified: Mapped[bool] = mapped_column(Boolean, default=False)


class InstrumentAlias(Base):
    """Symbol brokera → instrument. Pozwala na mapowanie zmian tickerów i różnych zapisów u brokerów."""

    __tablename__ = "instrument_aliases"
    __table_args__ = (UniqueConstraint("source", "symbol", name="uq_alias"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(20))
    symbol: Mapped[str] = mapped_column(String(64))
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"))


class ImportBatch(Base):
    __tablename__ = "import_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    broker: Mapped[str] = mapped_column(String(20))
    filename: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20))  # OK | DO_WYJASNIENIA | ZAAKCEPTOWANY
    summary: Mapped[str] = mapped_column(Text, default="{}")  # JSON
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint("account_id", "fingerprint", name="uq_tx_fingerprint"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    instrument_id: Mapped[int | None] = mapped_column(ForeignKey("instruments.id"), nullable=True, index=True)
    type: Mapped[str] = mapped_column(String(20))
    date: Mapped[date] = mapped_column(Date, index=True)
    time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    quantity: Mapped[float | None] = mapped_column(Float, nullable=True)
    price: Mapped[float | None] = mapped_column(Float, nullable=True)  # w walucie instrumentu
    amount: Mapped[float] = mapped_column(Float, default=0.0)  # znakowany wpływ na gotówkę
    currency: Mapped[str] = mapped_column(String(3))
    commission: Mapped[float | None] = mapped_column(Float, nullable=True)  # informacyjnie (zawarta w amount)
    cost_basis: Mapped[float | None] = mapped_column(Float, nullable=True)  # dla SECURITY_IN (w `currency`)
    group_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    import_batch_id: Mapped[int | None] = mapped_column(
        ForeignKey("import_batches.id", ondelete="CASCADE"), nullable=True, index=True
    )
    source: Mapped[str] = mapped_column(String(20), default="MANUAL")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    account: Mapped[Account] = relationship(lazy="joined")
    instrument: Mapped[Instrument | None] = relationship(lazy="joined")


class PriceHistory(Base):
    """Dzienne zamknięcia z Yahoo (skorygowane o splity tak jak podaje Yahoo – odkorygowanie w locie)."""

    __tablename__ = "price_history"
    __table_args__ = (UniqueConstraint("symbol", "date", name="uq_price"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(64), index=True)
    date: Mapped[date] = mapped_column(Date)
    close: Mapped[float] = mapped_column(Float)


class SplitEvent(Base):
    __tablename__ = "split_events"
    __table_args__ = (UniqueConstraint("symbol", "date", name="uq_split"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(64), index=True)
    date: Mapped[date] = mapped_column(Date)
    ratio: Mapped[float] = mapped_column(Float)  # np. 4.0 dla splitu 4:1, 0.1 dla scalenia 1:10


class MarketMeta(Base):
    __tablename__ = "market_meta"

    symbol: Mapped[str] = mapped_column(String(64), primary_key=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    price_divisor: Mapped[float] = mapped_column(Float, default=1.0)  # 100 dla GBp/ZAc/ILA
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    instrument_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    exchange: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    previous_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    history_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    history_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str | None] = mapped_column(String(16), nullable=True)  # yahoo | stooq | cross
    quote_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # ostatnie pytanie o kurs (UTC)


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
