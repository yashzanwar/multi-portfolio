"""Shared application state and FastAPI dependencies."""

import asyncio
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.algo.engine import AlgoEngine
from app.brokers.base import BrokerAdapter
from app.market_data.base import MarketDataProvider
from app.services.positions import PositionBook
from app.services.valuation import ValuationEngine


@dataclass
class AppState:
    session_factory: async_sessionmaker[AsyncSession]
    adapters: dict[str, BrokerAdapter] = field(default_factory=dict)
    account_adapters: dict[str, BrokerAdapter] = field(default_factory=dict)
    valuation: ValuationEngine | None = None
    positions: PositionBook | None = None
    market_data: MarketDataProvider | None = None
    market_data_task: asyncio.Task[None] | None = None
    market_data_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    market_data_refresh_task: asyncio.Task[None] | None = None
    market_data_refresh_pending: bool = False
    algo: AlgoEngine | None = None
    ws_clients: set[asyncio.Queue[dict[str, object]]] = field(default_factory=set)


_state: AppState | None = None


def init_state(state: AppState) -> None:
    global _state
    _state = state


def get_state() -> AppState:
    if _state is None:
        raise RuntimeError("app state not initialized")
    return _state
