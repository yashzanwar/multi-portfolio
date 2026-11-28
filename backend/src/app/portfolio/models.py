"""Canonical domain models shared by all broker adapters and the API layer."""

from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field


class Exchange(StrEnum):
    NSE = "NSE"
    BSE = "BSE"
    NFO = "NFO"
    BFO = "BFO"
    CDS = "CDS"
    MCX = "MCX"


class InstrumentType(StrEnum):
    EQUITY = "EQUITY"
    FUTURES = "FUTURES"
    OPTIONS = "OPTIONS"


class BrokerName(StrEnum):
    KITE = "kite"
    ANGEL_ONE = "angel_one"
    UPSTOX = "upstox"
    GROWW = "groww"


class SecurityIdentity(BaseModel):
    """Canonical key used to decide whether two rows describe the same security.

    Equity keys on ISIN; derivatives (no ISIN) key on
    (exchange, tradingsymbol, expiry, strike, option_type).
    """

    model_config = ConfigDict(frozen=True)

    instrument_type: InstrumentType
    isin: str | None = None
    exchange: Exchange
    tradingsymbol: str
    expiry: date | None = None
    strike: Decimal | None = None
    option_type: str | None = Field(default=None, pattern="^(CE|PE)$")


class Security(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    identity: SecurityIdentity
    company_name: str | None = None
    sector: str | None = None

    @property
    def symbol(self) -> str:
        return self.identity.tradingsymbol


class NormalizedHolding(BaseModel):
    """One broker account's delivery holding, normalized to canonical form."""

    model_config = ConfigDict(frozen=True)

    account_id: UUID
    identity: SecurityIdentity
    quantity: Decimal
    average_cost: Decimal
    last_price: Decimal | None = None
    prev_close: Decimal | None = None
    as_of: datetime = Field(default_factory=lambda: datetime.now(UTC))


class NormalizedPosition(BaseModel):
    """One broker account's open position (intraday or F&O). Never merged into holdings."""

    model_config = ConfigDict(frozen=True)

    account_id: UUID
    identity: SecurityIdentity
    quantity: Decimal
    average_price: Decimal
    last_price: Decimal | None = None
    prev_close: Decimal | None = None
    product: str
    realized_pnl: Decimal = Decimal("0")
    as_of: datetime = Field(default_factory=lambda: datetime.now(UTC))


class AccountSlice(BaseModel):
    """Per-account contribution inside a consolidated holding."""

    model_config = ConfigDict(frozen=True)

    account_id: UUID
    account_name: str
    broker: BrokerName
    quantity: Decimal
    average_cost: Decimal
    invested_value: Decimal


class ConsolidatedHolding(BaseModel):
    """One security aggregated across every account that holds it."""

    security: Security
    quantity: Decimal
    average_cost: Decimal
    invested_value: Decimal
    ltp: Decimal | None = None
    prev_close: Decimal | None = None
    current_value: Decimal | None = None
    unrealized_pnl: Decimal | None = None
    pnl_percent: Decimal | None = None
    day_pnl: Decimal | None = None
    stale: bool = False
    accounts: list[AccountSlice] = Field(default_factory=list)


class AccountAllocation(BaseModel):
    account_id: UUID
    account_name: str
    broker: BrokerName
    current_value: Decimal
    weight_percent: Decimal


class PortfolioSummary(BaseModel):
    invested_value: Decimal
    current_value: Decimal
    unrealized_pnl: Decimal
    pnl_percent: Decimal | None
    day_pnl: Decimal | None
    day_pnl_percent: Decimal | None
    holdings_count: int
    stale_accounts: int
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
