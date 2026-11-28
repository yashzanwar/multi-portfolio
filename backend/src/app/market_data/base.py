"""Market data provider protocol. The portfolio engine never cares where
a price comes from — providers are swappable behind this interface."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class Tick:
    instrument_token: str
    ltp: Decimal
    received_at: datetime
    prev_close: Decimal | None = None
    # Populated only by depth (SnapQuote) subscriptions.
    best_bid: Decimal | None = None
    best_ask: Decimal | None = None
    bid_qty: int | None = None
    ask_qty: int | None = None
    # Top-5 depth as (price, qty); bids best-first (desc), asks best-first (asc).
    bid_levels: tuple[tuple[Decimal, int], ...] = ()
    ask_levels: tuple[tuple[Decimal, int], ...] = ()


class MarketDataProvider(Protocol):
    async def connect(self) -> None: ...

    async def subscribe(self, tokens: list[str]) -> None: ...

    async def unsubscribe(self, tokens: list[str]) -> None: ...

    async def get_ltp(self, tokens: list[str]) -> dict[str, Decimal]: ...

    def stream(self) -> AsyncIterator[Tick]: ...

    async def close(self) -> None: ...
