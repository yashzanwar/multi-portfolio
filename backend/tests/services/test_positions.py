"""Live position state and tick-driven P&L updates."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.db.models import Account, BrokerInstrument, PositionRow, SecurityRow
from app.market_data.base import Tick
from app.services.positions import PositionBook


@pytest.fixture
async def session_factory():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def test_tick_updates_position_snapshot_and_delta(session_factory) -> None:
    async with session_factory() as db:
        account = Account(broker="angel_one", nickname="Trading", masked_account_id="****1")
        security = SecurityRow(
            tradingsymbol="NIFTY26SEPFUT",
            exchange="NFO",
            instrument_type="FUTURES",
        )
        db.add_all([account, security])
        await db.flush()
        db.add_all(
            [
                PositionRow(
                    account_id=account.id,
                    security_id=security.id,
                    quantity=Decimal("-50"),
                    average_price=Decimal("25000"),
                    last_price=Decimal("24900"),
                    prev_close=Decimal("24950"),
                    product="CARRYFORWARD",
                    realized_pnl=Decimal("250"),
                ),
                BrokerInstrument(
                    broker="angel_one",
                    broker_symbol="NIFTY26SEPFUT",
                    exchange="NFO",
                    instrument_token="101",
                    security_id=security.id,
                ),
            ]
        )
        await db.commit()

    book = PositionBook(session_factory)
    await book.load()
    updates = await book.apply_tick(
        Tick(
            instrument_token="101",
            ltp=Decimal("24850"),
            prev_close=Decimal("24925"),
            received_at=datetime.now(UTC),
        )
    )

    position = book.positions[0]
    assert position.ltp == Decimal("24850")
    assert position.prev_close == Decimal("24925")
    assert position.unrealized_pnl == Decimal("7500")
    assert position.total_pnl == Decimal("7750")
    assert position.day_pnl == Decimal("3750")
    assert updates == [
        {
            "type": "position_price_update",
            "position_id": position.id,
            "security": "NIFTY26SEPFUT",
            "ltp": "24850",
            "unrealized_pnl": "7500",
            "total_pnl": "7750",
            "day_pnl": "3750",
        }
    ]
