"""SQLAlchemy models. PostgreSQL-compatible DDL; money columns use DecimalString."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, DecimalString


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_uuid() -> str:
    return str(uuid.uuid4())


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    broker: Mapped[str] = mapped_column(String(20), nullable=False)
    nickname: Mapped[str] = mapped_column(String(100), nullable=False)
    masked_account_id: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="needs_reconnect")
    access_token_encrypted: Mapped[str | None] = mapped_column(Text)
    refresh_token_encrypted: Mapped[str | None] = mapped_column(Text)
    feed_token_encrypted: Mapped[str | None] = mapped_column(Text)
    totp_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    holdings: Mapped[list["HoldingRow"]] = relationship(back_populates="account")
    positions: Mapped[list["PositionRow"]] = relationship(back_populates="account")


class BrokerCredential(Base):
    __tablename__ = "broker_credentials"

    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    broker: Mapped[str] = mapped_column(String(20), nullable=False)
    api_key_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    api_secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False)


class BrokerLoginCredential(Base):
    """Encrypted web-login credentials for unattended broker logins (Zerodha)."""

    __tablename__ = "broker_login_credentials"

    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    broker: Mapped[str] = mapped_column(String(20), nullable=False)
    user_id_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    password_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    totp_secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False)


class IntegrationCredential(Base):
    """Encrypted credentials for non-broker integrations (e.g. Gmail for OTPs)."""

    __tablename__ = "integration_credentials"

    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    username_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class RealisedSnapshot(Base):
    """Cached realised P&L per account and financial year (JSON payload)."""

    __tablename__ = "realised_snapshots"

    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    fy_start: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # ok | error
    error: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MfHolding(Base):
    """One mutual fund scheme in one folio, as of the latest imported CAS."""

    __tablename__ = "mf_holdings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    folio: Mapped[str] = mapped_column(String(40), nullable=False)
    isin: Mapped[str] = mapped_column(String(12), nullable=False)
    amfi_code: Mapped[str | None] = mapped_column(String(12), index=True)
    scheme: Mapped[str] = mapped_column(String(255), nullable=False)
    amc: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    category: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    rta: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    units: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    cost: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    nav: Mapped[Decimal | None] = mapped_column(DecimalString(38))
    nav_date: Mapped[date | None] = mapped_column(Date)
    prev_nav: Mapped[Decimal | None] = mapped_column(DecimalString(38))
    statement_date: Mapped[date] = mapped_column(Date, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    __table_args__ = (UniqueConstraint("folio", "isin", name="uq_mf_holding_folio_isin"),)


class MfScheme(Base):
    """Every scheme seen in a CAS (including fully redeemed ones), for its fund type."""

    __tablename__ = "mf_schemes"

    isin: Mapped[str] = mapped_column(String(12), primary_key=True)
    scheme: Mapped[str] = mapped_column(String(255), nullable=False)
    amc: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    category: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    amfi_code: Mapped[str | None] = mapped_column(String(12))


class MfTransaction(Base):
    __tablename__ = "mf_transactions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    dedupe_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    folio: Mapped[str] = mapped_column(String(40), nullable=False)
    isin: Mapped[str] = mapped_column(String(12), nullable=False)
    scheme: Mapped[str] = mapped_column(String(255), nullable=False)
    txn_date: Mapped[date] = mapped_column(Date, nullable=False)
    txn_type: Mapped[str] = mapped_column(String(40), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    amount: Mapped[Decimal | None] = mapped_column(DecimalString(38))
    units: Mapped[Decimal | None] = mapped_column(DecimalString(38))
    nav: Mapped[Decimal | None] = mapped_column(DecimalString(38))

    __table_args__ = (Index("ix_mf_transactions_folio_isin_date", "folio", "isin", "txn_date"),)


class MfSyncRun(Base):
    """One CAS refresh attempt (request -> email -> import) or manual upload."""

    __tablename__ = "mf_sync_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    trigger: Mapped[str] = mapped_column(String(20), nullable=False)  # scheduled|manual|upload
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # running|ok|error
    step: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    reference: Mapped[str | None] = mapped_column(String(40))
    error: Mapped[str | None] = mapped_column(Text)
    schemes: Mapped[int | None] = mapped_column()
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SecurityRow(Base):
    __tablename__ = "securities"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    isin: Mapped[str | None] = mapped_column(String(12), index=True)
    instrument_type: Mapped[str] = mapped_column(String(10), nullable=False, default="EQUITY")
    tradingsymbol: Mapped[str] = mapped_column(String(64), nullable=False)
    exchange: Mapped[str] = mapped_column(String(10), nullable=False)
    company_name: Mapped[str | None] = mapped_column(String(255))
    sector: Mapped[str | None] = mapped_column(String(100))
    expiry: Mapped[date | None] = mapped_column(Date)
    strike: Mapped[Decimal | None] = mapped_column(DecimalString(38))
    option_type: Mapped[str | None] = mapped_column(String(2))

    __table_args__ = (
        UniqueConstraint(
            "instrument_type",
            "isin",
            "exchange",
            "tradingsymbol",
            "expiry",
            "strike",
            "option_type",
            name="uq_security_identity",
        ),
    )


class BrokerInstrument(Base):
    __tablename__ = "broker_instruments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    broker: Mapped[str] = mapped_column(String(20), nullable=False)
    broker_symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    exchange: Mapped[str] = mapped_column(String(10), nullable=False)
    instrument_token: Mapped[str | None] = mapped_column(String(64))
    security_id: Mapped[str] = mapped_column(ForeignKey("securities.id"), nullable=False)

    __table_args__ = (
        UniqueConstraint("broker", "broker_symbol", "exchange", name="uq_broker_instrument"),
        Index("ix_broker_instruments_token", "broker", "instrument_token"),
    )


class HoldingRow(Base):
    __tablename__ = "holdings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    security_id: Mapped[str] = mapped_column(ForeignKey("securities.id"), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    average_cost: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    last_price: Mapped[Decimal | None] = mapped_column(DecimalString(38))
    prev_close: Mapped[Decimal | None] = mapped_column(DecimalString(38))
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    account: Mapped[Account] = relationship(back_populates="holdings")

    __table_args__ = (
        UniqueConstraint("account_id", "security_id", name="uq_holding_account_security"),
    )


class PositionRow(Base):
    __tablename__ = "positions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    security_id: Mapped[str] = mapped_column(ForeignKey("securities.id"), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    average_price: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    last_price: Mapped[Decimal | None] = mapped_column(DecimalString(38))
    prev_close: Mapped[Decimal | None] = mapped_column(DecimalString(38))
    product: Mapped[str] = mapped_column(String(10), nullable=False)
    realized_pnl: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False, default="0")
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    account: Mapped[Account] = relationship(back_populates="positions")


class PriceSnapshot(Base):
    __tablename__ = "price_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    security_id: Mapped[str] = mapped_column(ForeignKey("securities.id"), nullable=False)
    price: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    __table_args__ = (Index("ix_price_snapshots_security_time", "security_id", "captured_at"),)


class PortfolioSnapshot(Base):
    __tablename__ = "portfolio_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    captured_on: Mapped[date] = mapped_column(Date, nullable=False, unique=True)
    invested_value: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    current_value: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    unrealized_pnl: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    day_pnl: Mapped[Decimal | None] = mapped_column(DecimalString(38))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SyncRun(Base):
    __tablename__ = "sync_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(40))
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    holdings_count: Mapped[Decimal | None] = mapped_column(DecimalString(38))


class AlgoSetting(Base):
    __tablename__ = "algo_settings"

    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class AlgoTrade(Base):
    """One cash-futures pair position (paper or live)."""

    __tablename__ = "algo_trades"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    mode: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    expiry: Mapped[date] = mapped_column(Date, nullable=False)
    lot_size: Mapped[int] = mapped_column(nullable=False)
    qty: Mapped[int] = mapped_column(nullable=False)
    spot_token: Mapped[str] = mapped_column(String(32), nullable=False)
    spot_symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    fut_token: Mapped[str] = mapped_column(String(32), nullable=False)
    fut_symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    tick_size: Mapped[Decimal] = mapped_column(DecimalString(20), nullable=False)
    spot_entry: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    fut_entry: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    spot_exit: Mapped[Decimal | None] = mapped_column(DecimalString(38))
    fut_exit: Mapped[Decimal | None] = mapped_column(DecimalString(38))
    capital_required: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    expected_annual_pct: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    expected_net_pnl: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    costs: Mapped[Decimal | None] = mapped_column(DecimalString(38))
    realized_pnl: Mapped[Decimal | None] = mapped_column(DecimalString(38))
    exit_reason: Mapped[str | None] = mapped_column(String(30))
    message: Mapped[str | None] = mapped_column(Text)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_algo_trades_status", "status"),)


class AlgoOrder(Base):
    __tablename__ = "algo_orders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    trade_id: Mapped[str | None] = mapped_column(ForeignKey("algo_trades.id"))
    mode: Mapped[str] = mapped_column(String(10), nullable=False)
    purpose: Mapped[str] = mapped_column(String(10), nullable=False)
    leg: Mapped[str] = mapped_column(String(5), nullable=False)
    broker_order_id: Mapped[str] = mapped_column(String(64), nullable=False)
    tradingsymbol: Mapped[str] = mapped_column(String(64), nullable=False)
    side: Mapped[str] = mapped_column(String(4), nullable=False)
    qty: Mapped[int] = mapped_column(nullable=False)
    limit_price: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    filled_qty: Mapped[int] = mapped_column(nullable=False, default=0)
    avg_price: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False, default="0")
    message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AlgoWhatIf(Base):
    """Virtual trade opened whenever a stock crosses the entry threshold."""

    __tablename__ = "algo_what_ifs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    pair_key: Mapped[str] = mapped_column(String(80), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    expiry: Mapped[date] = mapped_column(Date, nullable=False)
    qty: Mapped[int] = mapped_column(nullable=False)
    spot_entry: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    fut_entry: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    capital_required: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    expected_annual_pct: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="open")
    current_pnl: Mapped[Decimal] = mapped_column(DecimalString(38), nullable=False, default="0")
    current_annual_pct: Mapped[Decimal] = mapped_column(
        DecimalString(38), nullable=False, default="0"
    )
    exit_reason: Mapped[str | None] = mapped_column(String(30))
    traded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_algo_what_ifs_status", "status"),)


class AlgoBacktestRun(Base):
    __tablename__ = "algo_backtest_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    start: Mapped[date] = mapped_column(Date, nullable=False)
    end: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="running")
    params: Mapped[str] = mapped_column(Text, nullable=False)
    result: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AlgoEvent(Base):
    __tablename__ = "algo_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    level: Mapped[str] = mapped_column(String(10), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
