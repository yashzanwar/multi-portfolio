"""Valuation engine: tick application, delta emission, fallback chain."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.db.models import Account, HoldingRow, SecurityRow
from app.market_data.base import Tick
from app.portfolio.consolidator import consolidation_key
from app.portfolio.models import Exchange, InstrumentType, SecurityIdentity
from app.services.valuation import ValuationEngine, resolve_prices_with_fallback

RELIANCE = SecurityIdentity(
    instrument_type=InstrumentType.EQUITY,
    isin="INE002A01018",
    exchange=Exchange.NSE,
    tradingsymbol="RELIANCE",
)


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


async def seed(factory) -> None:
    async with factory() as db:
        acct = Account(broker="kite", nickname="Personal", masked_account_id="****1")
        sec = SecurityRow(
            isin="INE002A01018", tradingsymbol="RELIANCE", exchange="NSE", instrument_type="EQUITY"
        )
        db.add_all([acct, sec])
        await db.flush()
        db.add(
            HoldingRow(
                account_id=acct.id,
                security_id=sec.id,
                quantity=Decimal("100"),
                average_cost=Decimal("1200"),
                last_price=Decimal("1425.20"),
                prev_close=Decimal("1420.00"),
            )
        )
        await db.commit()


def tick(token: str, ltp: str, prev_close: str | None = None) -> Tick:
    return Tick(
        instrument_token=token,
        ltp=Decimal(ltp),
        received_at=datetime.now(UTC),
        prev_close=Decimal(prev_close) if prev_close is not None else None,
    )


async def test_load_builds_consolidated_portfolio(session_factory) -> None:
    await seed(session_factory)
    engine = ValuationEngine(session_factory)
    await engine.load()
    assert len(engine.holdings) == 1
    assert engine.summary is not None
    assert engine.summary.current_value == Decimal("100") * Decimal("1425.20")
    assert engine.summary.invested_value == Decimal("120000")


async def test_tick_recomputes_only_affected_security(session_factory) -> None:
    await seed(session_factory)
    deltas: list[dict] = []
    engine = ValuationEngine(session_factory, on_update=deltas.append)
    await engine.load()
    engine.map_token("2885", RELIANCE)

    await engine.apply_tick(tick("2885", "1450.00"))

    assert len(deltas) == 1
    delta = deltas[0]
    assert delta["type"] == "price_update"
    assert delta["ltp"] == "1450.00"
    # 100 * 1450 = 145000; invested 120000; pnl 25000
    assert delta["current_value"] == "145000.00"
    assert delta["unrealized_pnl"] == "25000.00"
    assert delta["summary"]["invested_value"] == "120000"
    assert Decimal(delta["summary"]["pnl_percent"]) == Decimal("25000") / Decimal(
        "120000"
    ) * Decimal("100")
    # Day P&L: 100 * (1450 - 1420) = 3000
    assert delta["summary"]["day_pnl"] == "3000.00"
    assert Decimal(delta["summary"]["day_pnl_percent"]) == Decimal("3000") / Decimal(
        "142000"
    ) * Decimal("100")
    assert datetime.fromisoformat(delta["summary"]["updated_at"]).tzinfo is not None


async def test_tick_replaces_stale_previous_close(session_factory) -> None:
    await seed(session_factory)
    deltas: list[dict] = []
    engine = ValuationEngine(session_factory, on_update=deltas.append)
    await engine.load()
    engine.map_token("2885", RELIANCE)

    await engine.apply_tick(tick("2885", "1410.00", prev_close="1400.00"))

    assert engine.holdings[0].prev_close == Decimal("1400.00")
    assert deltas[0]["day_pnl"] == "1000.00"


async def test_unknown_token_is_ignored(session_factory) -> None:
    await seed(session_factory)
    deltas: list[dict] = []
    engine = ValuationEngine(session_factory, on_update=deltas.append)
    await engine.load()
    await engine.apply_tick(tick("unknown-token", "1.00"))
    assert deltas == []


class FakeProvider:
    def __init__(self, *, ws_fails: bool = False, quotes: dict[str, Decimal] | None = None):
        self.connected = False
        self._ws_fails = ws_fails
        self._quotes = quotes or {}
        self.subscribed: list[str] = []

    async def connect(self) -> None:
        if self._ws_fails:
            raise ConnectionError("ws down")
        self.connected = True

    async def subscribe(self, tokens: list[str]) -> None:
        if self._ws_fails:
            raise ConnectionError("ws down")
        self.subscribed.extend(tokens)

    async def get_ltp(self, tokens: list[str]) -> dict[str, Decimal]:
        return {t: self._quotes[t] for t in tokens if t in self._quotes}


async def test_fallback_to_rest_when_ws_down(session_factory) -> None:
    await seed(session_factory)
    deltas: list[dict] = []
    engine = ValuationEngine(session_factory, on_update=deltas.append)
    await engine.load()

    provider = FakeProvider(ws_fails=True, quotes={"2885": Decimal("1430.00")})
    await resolve_prices_with_fallback(engine, provider, {"2885": RELIANCE})  # type: ignore[arg-type]

    # REST fallback pushed the price through as a tick.
    assert any(d["ltp"] == "1430.00" for d in deltas)


async def test_no_provider_keeps_broker_prices(session_factory) -> None:
    await seed(session_factory)
    engine = ValuationEngine(session_factory)
    await engine.load()
    await resolve_prices_with_fallback(engine, None, {"2885": RELIANCE})
    # Broker-reported last_price still values the portfolio.
    assert engine.summary is not None
    assert engine.summary.current_value == Decimal("100") * Decimal("1425.20")


def test_consolidation_key_stable_for_token_map() -> None:
    bse = RELIANCE.model_copy(update={"exchange": Exchange.BSE})
    assert consolidation_key(RELIANCE) == consolidation_key(bse)


async def test_load_skips_disabled_accounts(session_factory) -> None:
    await seed(session_factory)
    async with session_factory() as db:
        acct = (await db.execute(Account.__table__.select())).first()
        stored = await db.get(Account, acct.id)
        stored.enabled = False
        await db.commit()
    engine = ValuationEngine(session_factory)
    await engine.load()
    assert engine.holdings == []
