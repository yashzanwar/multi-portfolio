"""Algo configuration. Persisted as JSON in the algo_settings table."""

from datetime import time
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class AlgoConfig(BaseModel):
    mode: Literal["paper", "live"] = "paper"
    enabled: bool = False
    kill_switch: bool = False

    # Capital
    capital: Decimal = Decimal("500000")
    max_open_trades: int = Field(default=2, ge=1)
    max_capital_per_trade_pct: Decimal = Decimal("100")
    futures_margin_pct: Decimal = Decimal("20")
    margin_buffer_pct: Decimal = Decimal("30")
    daily_loss_limit: Decimal = Decimal("5000")

    # Entry filters
    min_annual_return_pct: Decimal = Decimal("9")
    risk_free_rate_pct: Decimal = Decimal("7")
    max_spread_pct: Decimal = Decimal("0.05")
    min_days_to_expiry: int = 3
    max_days_to_expiry: int = 35
    blocklist: list[str] = Field(default_factory=list)
    # Gaps this large are almost always bad data, a ban or an event, not an arbitrage.
    max_basis_pct: Decimal = Decimal("2.0")
    max_annual_return_pct: Decimal = Decimal("40")
    skip_fno_ban: bool = True
    skip_corporate_actions: bool = True

    # Exit early once the gap still to be earned, annualised over the days
    # left, falls below this hurdle (money is better used elsewhere).
    exit_hurdle_annual_pct: Decimal = Decimal("9")
    expiry_exit_time: time = time(14, 30)

    # Session windows (IST)
    entry_start: time = time(9, 20)
    entry_end: time = time(15, 15)
    session_end: time = time(15, 25)

    # Execution
    fut_leg_timeout_sec: float = 5
    spot_leg_timeout_sec: float = 3
    max_reprice_attempts: int = 3
    reprice_step_pct: Decimal = Decimal("0.05")

    # Engine cadence
    scan_interval_sec: float = 5
    # No tick from any instrument for this long during market hours = stalled feed.
    feed_stale_sec: float = 10
    record_interval_sec: float = 10

    # Backtest reporting: idle cash assumed parked in a liquid ETF/fund.
    idle_cash_yield_pct: Decimal = Decimal("6.5")
    settlement_buffer_days: int = Field(default=1, ge=0)
