"""Partial-failure isolation: one broker down must not destroy the portfolio."""

from decimal import Decimal

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.brokers.base import BrokerHolding, BrokerPosition, BrokerSession
from app.brokers.errors import AuthenticationExpiredError, BrokerConnectionError
from app.database import Base
from app.db.models import Account, HoldingRow, PositionRow, SecurityRow
from app.portfolio.models import Exchange, InstrumentType, SecurityIdentity
from app.security import secrets
from app.services.account_service import store_session
from app.services.sync import sync_all

RELIANCE = SecurityIdentity(
    instrument_type=InstrumentType.EQUITY,
    isin="INE002A01018",
    exchange=Exchange.NSE,
    tradingsymbol="RELIANCE",
)


class FakeAdapter:
    base_url = "https://broker.test"

    def __init__(
        self,
        broker: str,
        holdings: list[BrokerHolding] | None = None,
        positions: list[BrokerPosition] | None = None,
        error=None,
    ):
        self.broker = broker
        self._holdings = holdings or []
        self._positions = positions or []
        self._error = error

    def create_client(self):
        return httpx.AsyncClient(base_url=self.base_url, timeout=30)

    async def fetch_holdings(self, session, client):
        assert str(client.base_url) == self.base_url
        if self._error:
            raise self._error
        return self._holdings

    async def fetch_positions(self, session, client):
        return self._positions


def holding(qty: str, avg: str) -> BrokerHolding:
    return BrokerHolding(
        identity=RELIANCE,
        quantity=Decimal(qty),
        average_cost=Decimal(avg),
        last_price=Decimal("1425.20"),
        prev_close=Decimal("1420.00"),
        broker_symbol="RELIANCE",
    )


@pytest.fixture
async def session_factory(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    secrets.reset_fernet_for_tests()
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
    secrets.reset_fernet_for_tests()


def make_account(broker: str, nickname: str) -> Account:
    acct = Account(broker=broker, nickname=nickname, masked_account_id="****0000")
    store_session(acct, BrokerSession(access_token=f"{broker}-token"))
    return acct


async def test_all_accounts_sync_successfully(session_factory) -> None:
    async with session_factory() as db:
        a1, a2 = make_account("kite", "Personal"), make_account("angel_one", "Trading")
        db.add_all([a1, a2])
        await db.commit()

        adapters = {
            "kite": FakeAdapter("kite", [holding("50", "1200")]),
            "angel_one": FakeAdapter("angel_one", [holding("40", "1240")]),
        }
        accounts = (await db.execute(select(Account))).scalars().all()

    report = await sync_all(accounts, adapters, session_factory)
    assert report.ok_accounts == 2
    assert report.failed_accounts == 0

    async with session_factory() as db:
        rows = (await db.execute(select(HoldingRow))).scalars().all()
        assert len(rows) == 2
        # Both accounts' RELIANCE resolve to the SAME canonical security.
        assert rows[0].security_id == rows[1].security_id


async def test_one_broker_down_keeps_others(session_factory) -> None:
    async with session_factory() as db:
        good = make_account("kite", "Personal")
        bad = make_account("upstox", "Long Term")
        db.add_all([good, bad])
        await db.commit()
        adapters = {
            "kite": FakeAdapter("kite", [holding("50", "1200")]),
            "upstox": FakeAdapter(
                "upstox", error=BrokerConnectionError("upstox down", broker="upstox")
            ),
        }
        accounts = (await db.execute(select(Account))).scalars().all()

    report = await sync_all(accounts, adapters, session_factory)
    assert report.ok_accounts == 1
    assert report.failed_accounts == 1
    failed = next(o for o in report.outcomes if o.status != "ok")
    assert failed.broker == "upstox"
    assert failed.error_code == "BROKER_UNREACHABLE"

    async with session_factory() as db:
        # The healthy account's holdings were still written.
        rows = (await db.execute(select(HoldingRow))).scalars().all()
        assert len(rows) == 1
        statuses = {a.nickname: a.status for a in (await db.execute(select(Account))).scalars()}
        assert statuses["Personal"] == "connected"
        assert statuses["Long Term"] == "error"


async def test_expired_token_marks_needs_reconnect(session_factory) -> None:
    async with session_factory() as db:
        acct = make_account("kite", "Family")
        db.add(acct)
        await db.commit()
        adapters = {
            "kite": FakeAdapter("kite", error=AuthenticationExpiredError("expired", broker="kite"))
        }
        accounts = (await db.execute(select(Account))).scalars().all()

    report = await sync_all(accounts, adapters, session_factory)
    assert report.outcomes[0].status == "auth_expired"
    async with session_factory() as db:
        refreshed = (await db.execute(select(Account))).scalar_one()
        assert refreshed.status == "needs_reconnect"


async def test_failed_sync_preserves_previous_holdings(session_factory) -> None:
    """A failed re-sync must not wipe the last good holdings snapshot."""
    async with session_factory() as db:
        acct = make_account("kite", "Personal")
        db.add(acct)
        await db.commit()
        sec = SecurityRow(
            isin="INE002A01018", tradingsymbol="RELIANCE", exchange="NSE", instrument_type="EQUITY"
        )
        db.add(sec)
        await db.flush()
        db.add(
            HoldingRow(
                account_id=acct.id,
                security_id=sec.id,
                quantity=Decimal("50"),
                average_cost=Decimal("1200"),
            )
        )
        await db.commit()
        adapters = {"kite": FakeAdapter("kite", error=BrokerConnectionError("down", broker="kite"))}
        accounts = (await db.execute(select(Account))).scalars().all()

    await sync_all(accounts, adapters, session_factory)

    async with session_factory() as db:
        rows = (await db.execute(select(HoldingRow))).scalars().all()
        assert len(rows) == 1
        assert rows[0].quantity == Decimal("50")


async def test_symbol_only_position_prefers_isin_backed_security(session_factory) -> None:
    async with session_factory() as db:
        account = make_account("kite", "Trading")
        symbol_only = SecurityRow(
            tradingsymbol="APTUS", exchange="NSE", instrument_type="EQUITY"
        )
        canonical = SecurityRow(
            isin="INE852O01025",
            tradingsymbol="APTUS",
            exchange="NSE",
            instrument_type="EQUITY",
        )
        db.add_all([account, symbol_only, canonical])
        await db.commit()
        account_id = account.id
        canonical_id = canonical.id

    holding_identity = SecurityIdentity(
        instrument_type=InstrumentType.EQUITY,
        isin="INE852O01025",
        exchange=Exchange.NSE,
        tradingsymbol="APTUS",
    )
    position_identity = holding_identity.model_copy(update={"isin": None})
    adapter = FakeAdapter(
        "kite",
        holdings=[
            BrokerHolding(
                identity=holding_identity,
                quantity=Decimal("2203"),
                average_cost=Decimal("251.39"),
                broker_symbol="APTUS",
            )
        ],
        positions=[
            BrokerPosition(
                identity=position_identity,
                quantity=Decimal("417"),
                average_price=Decimal("239.84"),
                product="CNC",
            )
        ],
    )

    async with session_factory() as db:
        account = await db.get(Account, account_id)
        assert account is not None
    report = await sync_all([account], {"kite": adapter}, session_factory)

    assert report.ok_accounts == 1
    async with session_factory() as db:
        holding_row = (await db.execute(select(HoldingRow))).scalar_one()
        position_row = (await db.execute(select(PositionRow))).scalar_one()
        assert holding_row.security_id == canonical_id
        assert position_row.security_id == canonical_id
