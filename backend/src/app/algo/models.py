"""Core value types shared by scanner, executor, backtester and API."""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal


@dataclass(frozen=True)
class ArbPair:
    """One stock and one of its futures contracts."""

    symbol: str
    expiry: date
    lot_size: int
    spot_token: str
    spot_symbol: str
    fut_token: str
    fut_symbol: str
    tick_size: Decimal = Decimal("0.05")

    @property
    def key(self) -> str:
        return f"{self.symbol}:{self.expiry.isoformat()}"


Levels = tuple[tuple[Decimal, int], ...]


@dataclass(frozen=True)
class Quote:
    bid: Decimal
    ask: Decimal
    bid_qty: int = 0
    ask_qty: int = 0
    ltp: Decimal | None = None
    at: datetime | None = None
    bids: Levels = ()  # best first
    asks: Levels = ()  # best first

    def avg_price(self, side_levels: Levels, qty: int) -> Decimal | None:
        """Average fill price walking the book for `qty`. None if depth is short."""
        remaining, notional = qty, Decimal("0")
        for price, available in side_levels:
            take = min(remaining, available)
            notional += price * take
            remaining -= take
            if remaining == 0:
                return notional / qty
        return None

    def worst_price(self, side_levels: Levels, qty: int) -> Decimal | None:
        """Price of the deepest level needed to fill `qty` (the limit to send)."""
        remaining = qty
        for price, available in side_levels:
            remaining -= available
            if remaining <= 0:
                return price
        return None

    def buy_price(self, qty: int) -> Decimal:
        return self.avg_price(self.asks, qty) or self.ask if self.asks else self.ask

    def sell_price(self, qty: int) -> Decimal:
        return self.avg_price(self.bids, qty) or self.bid if self.bids else self.bid

    @property
    def mid(self) -> Decimal:
        return (self.bid + self.ask) / 2

    @property
    def spread_pct(self) -> Decimal:
        mid = self.mid
        return (self.ask - self.bid) / mid * 100 if mid > 0 else Decimal("0")


@dataclass(frozen=True)
class Opportunity:
    pair: ArbPair
    spot: Quote
    fut: Quote
    days_to_expiry: int
    qty: int
    basis: Decimal
    basis_pct: Decimal
    fair_fut: Decimal
    excess: Decimal
    gross_pnl: Decimal
    costs: Decimal
    net_pnl: Decimal
    capital_required: Decimal
    return_pct: Decimal
    annual_return_pct: Decimal
    tradable: bool
    reasons: list[str] = field(default_factory=list)
