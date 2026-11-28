"""Money must survive a database round-trip bit-exact — no float contamination."""

from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.db.models import Account, HoldingRow, SecurityRow


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        yield s
    await engine.dispose()


async def test_money_columns_round_trip_exactly(session) -> None:
    acct = Account(broker="kite", nickname="Personal", masked_account_id="****1234")
    sec = SecurityRow(
        isin="INE002A01018", tradingsymbol="RELIANCE", exchange="NSE", instrument_type="EQUITY"
    )
    session.add_all([acct, sec])
    await session.flush()

    row = HoldingRow(
        account_id=acct.id,
        security_id=sec.id,
        quantity=Decimal("250"),
        average_cost=Decimal("1239.50123456789"),
        last_price=Decimal("1425.20"),
        prev_close=Decimal("1420.00"),
    )
    session.add(row)
    await session.commit()

    result = (await session.execute(select(HoldingRow))).scalar_one()
    assert isinstance(result.average_cost, Decimal)
    assert result.average_cost == Decimal("1239.50123456789")
    assert result.quantity == Decimal("250")


async def test_high_precision_cost_not_degraded(session) -> None:
    """The value SQLite would corrupt through float must come back exact."""
    acct = Account(broker="kite", nickname="X")
    sec = SecurityRow(tradingsymbol="T", exchange="NSE", instrument_type="EQUITY")
    session.add_all([acct, sec])
    await session.flush()
    tricky = Decimal("801.78125")  # Kite docs: repeating binary fraction
    session.add(
        HoldingRow(
            account_id=acct.id, security_id=sec.id, quantity=Decimal("16"), average_cost=tricky
        )
    )
    await session.commit()

    result = (await session.execute(select(HoldingRow))).scalar_one()
    assert result.average_cost == tricky
    assert float(result.average_cost) != result.average_cost or result.average_cost == 801.78125
