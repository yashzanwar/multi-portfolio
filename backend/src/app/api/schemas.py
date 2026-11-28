"""API response schemas. All money leaves the backend as strings (Decimal
serialization); the frontend formats but never computes."""

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class ErrorEnvelope(BaseModel):
    code: str
    message: str


class HealthOut(BaseModel):
    status: str
    ready: bool
    version: str
    api_version: str
    timestamp: datetime


class AccountOut(BaseModel):
    id: str
    broker: str
    nickname: str
    masked_account_id: str
    status: str
    last_sync_at: datetime | None
    enabled: bool = True


class AccountConnectRequest(BaseModel):
    broker: str = Field(pattern="^(kite|angel_one|upstox|groww)$")
    account_id: str | None = Field(default=None, min_length=1, max_length=36)
    api_key: str | None = Field(default=None, min_length=1, max_length=4096)
    api_secret: str | None = Field(default=None, min_length=1, max_length=256)
    client_code: str | None = Field(default=None, min_length=1, max_length=64)
    pin: str | None = Field(default=None, min_length=1, max_length=32)
    totp_secret: str | None = Field(default=None, min_length=1, max_length=256)
    # Zerodha/Upstox unattended login (headless browser): Zerodha user ID + password,
    # or Upstox mobile number + 6-digit PIN. TOTP via setup key or QR image.
    user_id: str | None = Field(default=None, min_length=1, max_length=64)
    password: str | None = Field(default=None, min_length=1, max_length=128)
    totp_qr_image: str | None = Field(default=None, min_length=1, max_length=5_000_000)


class BrowserLoginCredentialsRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)
    totp_secret: str | None = Field(default=None, min_length=1, max_length=256)
    totp_qr_image: str | None = Field(default=None, min_length=1, max_length=5_000_000)


class AccountConnectResponse(BaseModel):
    login_url: str
    state: str


class AccountReconnectRequest(BaseModel):
    totp_code: str | None = Field(default=None, pattern=r"^\d{6}$")


class AccountPatchRequest(BaseModel):
    nickname: str | None = Field(default=None, max_length=100)
    enabled: bool | None = None


class AccountSliceOut(BaseModel):
    account_id: str
    account_name: str
    broker: str
    quantity: Decimal
    average_cost: Decimal
    invested_value: Decimal


class HoldingOut(BaseModel):
    security_id: str
    symbol: str
    company_name: str | None
    isin: str | None
    quantity: Decimal
    average_cost: Decimal
    ltp: Decimal | None
    invested_value: Decimal
    current_value: Decimal | None
    pnl: Decimal | None
    pnl_percent: Decimal | None
    day_pnl: Decimal | None
    stale: bool


class HoldingDetailOut(HoldingOut):
    prev_close: Decimal | None
    accounts: list[AccountSliceOut]


class PositionAccountOut(BaseModel):
    account_id: str
    account_name: str
    broker: str
    quantity: Decimal
    average_price: Decimal
    invested_value: Decimal


class PositionOut(BaseModel):
    id: str
    security_id: str
    position_type: str
    instrument_type: str
    symbol: str
    company_name: str | None
    exchange: str
    product: str
    quantity: Decimal
    average_price: Decimal
    ltp: Decimal | None
    invested_value: Decimal
    current_value: Decimal | None
    unrealized_pnl: Decimal | None
    realized_pnl: Decimal
    total_pnl: Decimal | None
    day_pnl: Decimal | None
    stale: bool
    accounts: list[PositionAccountOut]


class PositionsSummaryOut(BaseModel):
    positions_count: int
    unrealized_pnl: Decimal
    realized_pnl: Decimal
    total_pnl: Decimal
    day_pnl: Decimal
    unpriced_positions: int


class PositionsOut(BaseModel):
    items: list[PositionOut]
    summary: PositionsSummaryOut


class PortfolioSummaryOut(BaseModel):
    invested_value: Decimal
    current_value: Decimal
    unrealized_pnl: Decimal
    pnl_percent: Decimal | None
    day_pnl: Decimal | None
    day_pnl_percent: Decimal | None
    holdings_count: int
    stale_accounts: int
    updated_at: datetime


class NetWorthOut(BaseModel):
    """Stocks + mutual funds."""

    current_value: Decimal
    invested_value: Decimal
    pnl: Decimal
    pnl_percent: Decimal | None
    day_pnl: Decimal
    day_pnl_percent: Decimal | None
    stocks_value: Decimal
    mutual_funds_value: Decimal
    mutual_funds_xirr: Decimal | None


class DashboardOut(BaseModel):
    summary: PortfolioSummaryOut
    net_worth: NetWorthOut | None = None
    allocation: list["AllocationOut"]
    top_holdings: list[HoldingOut]
    accounts: list[AccountOut]


class AllocationOut(BaseModel):
    broker: str
    current_value: Decimal
    weight_percent: Decimal
    accounts: list[AccountOut] = Field(default_factory=list)


class PerformancePointOut(BaseModel):
    captured_on: str
    current_value: Decimal
    invested_value: Decimal
    pnl: Decimal


class PerformanceOut(BaseModel):
    range: str
    points: list[PerformancePointOut]
    has_history: bool


class SyncResultOut(BaseModel):
    ok_accounts: int
    failed_accounts: int
    outcomes: list[dict[str, object]]


class BrokerOut(BaseModel):
    name: str
    display_name: str
    auth_kind: str  # "oauth_redirect" | "automated_totp"


class RealisedSummaryOut(BaseModel):
    intraday: Decimal
    short_term: Decimal
    long_term: Decimal
    fno: Decimal
    other: Decimal
    total: Decimal


class RealisedAccountOut(BaseModel):
    account_id: str
    account_name: str
    broker: str
    status: str
    error: str | None
    fetched_at: datetime | None
    summary: RealisedSummaryOut | None
    charges: Decimal | None


class RealisedStockOut(BaseModel):
    account_id: str
    account_name: str
    broker: str
    symbol: str
    isin: str | None
    category: str
    quantity: Decimal
    buy_value: Decimal
    sell_value: Decimal
    profit: Decimal
    trades: int
    first_entry: date | None
    last_exit: date | None


class FinancialYearOut(BaseModel):
    start: int
    label: str


class RealisedOut(BaseModel):
    fy: FinancialYearOut
    available_years: list[FinancialYearOut]
    refreshing: bool
    totals: RealisedSummaryOut
    charges: Decimal
    accounts: list[RealisedAccountOut]
    stocks: list[RealisedStockOut]
