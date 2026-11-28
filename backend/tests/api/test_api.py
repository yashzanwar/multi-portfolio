"""API integration tests against a seeded in-memory database."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import deps
from app.api.deps import AppState, init_state
from app.api.routes import accounts as account_routes
from app.brokers.base import BrokerSession
from app.database import Base
from app.db.models import (
    Account,
    BrokerCredential,
    HoldingRow,
    PortfolioSnapshot,
    PositionRow,
    SecurityRow,
)
from app.main import app
from app.portfolio.models import BrokerName
from app.security import secrets
from app.services.positions import PositionBook
from app.services.valuation import ValuationEngine


@pytest.fixture
async def seeded_client():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as db:
        kite = Account(
            broker="kite", nickname="Personal", masked_account_id="****1234", status="connected"
        )
        angel = Account(
            broker="angel_one", nickname="Trading", masked_account_id="****5678", status="connected"
        )
        sec = SecurityRow(
            isin="INE002A01018",
            tradingsymbol="RELIANCE",
            exchange="NSE",
            instrument_type="EQUITY",
            company_name="Reliance Industries Ltd.",
        )
        db.add_all([kite, angel, sec])
        await db.flush()
        db.add_all(
            [
                HoldingRow(
                    account_id=kite.id,
                    security_id=sec.id,
                    quantity=Decimal("50"),
                    average_cost=Decimal("1200"),
                    last_price=Decimal("1425.20"),
                    prev_close=Decimal("1420.00"),
                ),
                HoldingRow(
                    account_id=angel.id,
                    security_id=sec.id,
                    quantity=Decimal("40"),
                    average_cost=Decimal("1240"),
                    last_price=Decimal("1425.20"),
                    prev_close=Decimal("1420.00"),
                ),
                PortfolioSnapshot(
                    captured_on=date(2026, 9, 4),
                    invested_value=Decimal("3600000"),
                    current_value=Decimal("4200000"),
                    unrealized_pnl=Decimal("600000"),
                ),
                PortfolioSnapshot(
                    captured_on=date(2026, 9, 5),
                    invested_value=Decimal("3600000"),
                    current_value=Decimal("4284320"),
                    unrealized_pnl=Decimal("684320"),
                ),
            ]
        )
        await db.commit()

    valuation = ValuationEngine(factory)
    await valuation.load()
    positions = PositionBook(factory)
    await positions.load()
    init_state(AppState(session_factory=factory, valuation=valuation, positions=positions))

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        yield client
    await engine.dispose()


async def test_health(seeded_client) -> None:
    resp = await seeded_client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["ready"] is True
    assert body["version"] == "0.1.0"
    assert body["api_version"] == "v1"
    assert datetime.fromisoformat(body["timestamp"]).tzinfo is not None


async def test_static_spa_fallback_does_not_shadow_api(seeded_client) -> None:
    response = await seeded_client.get("/holdings")
    assert response.status_code == 200
    assert '<div id="root"></div>' in response.text

    health = await seeded_client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["api_version"] == "v1"


async def test_dashboard_consolidates_and_allocates(seeded_client) -> None:
    resp = await seeded_client.get("/api/dashboard")
    assert resp.status_code == 200
    body = resp.json()
    summary = body["summary"]
    # 90 shares RELIANCE: invested = 50*1200 + 40*1240 = 109600; value = 90*1425.20
    assert Decimal(summary["invested_value"]) == Decimal("109600")
    assert Decimal(summary["current_value"]) == Decimal("128268.00")
    assert summary["holdings_count"] == 1
    # Allocation splits by broker, pro-rata by quantity.
    alloc = {a["broker"]: Decimal(a["current_value"]) for a in body["allocation"]}
    assert set(alloc) == {"kite", "angel_one"}
    total = sum(alloc.values(), Decimal("0"))
    assert total == Decimal("128268.00")


async def test_holdings_search_and_sort(seeded_client) -> None:
    resp = await seeded_client.get("/api/holdings", params={"q": "reliance"})
    assert resp.status_code == 200
    rows = resp.json()
    assert len(rows) == 1
    assert rows[0]["symbol"] == "RELIANCE"
    assert rows[0]["quantity"] == "90"

    empty = await seeded_client.get("/api/holdings", params={"q": "nonexistent"})
    assert empty.json() == []


async def test_holding_detail_shows_account_breakdown(seeded_client) -> None:
    resp = await seeded_client.get("/api/holdings/RELIANCE")
    assert resp.status_code == 200
    body = resp.json()
    slices = {s["account_name"]: s["quantity"] for s in body["accounts"]}
    assert slices == {"Personal": "50", "Trading": "40"}


async def test_holding_detail_404(seeded_client) -> None:
    resp = await seeded_client.get("/api/holdings/NOPE")
    assert resp.status_code == 404


async def test_positions_exclude_holdings_and_consolidate_delivery_trades(
    seeded_client,
) -> None:
    state = deps.get_state()
    async with state.session_factory() as db:
        accounts = (
            (await db.execute(select(Account).order_by(Account.broker.desc())))
            .scalars()
            .all()
        )
        security = (
            await db.execute(select(SecurityRow).where(SecurityRow.tradingsymbol == "RELIANCE"))
        ).scalar_one()
        db.add_all(
            [
                PositionRow(
                    account_id=accounts[0].id,
                    security_id=security.id,
                    quantity=Decimal("10"),
                    average_price=Decimal("1400"),
                    last_price=Decimal("1425.20"),
                    prev_close=Decimal("1420.00"),
                    product="CNC",
                    realized_pnl=Decimal("0"),
                ),
                PositionRow(
                    account_id=accounts[1].id,
                    security_id=security.id,
                    quantity=Decimal("20"),
                    average_price=Decimal("1410"),
                    last_price=Decimal("1425.20"),
                    prev_close=Decimal("1420.00"),
                    product="DELIVERY",
                    realized_pnl=Decimal("0"),
                ),
            ]
        )
        await db.commit()
    assert state.positions is not None
    await state.positions.load()

    response = await seeded_client.get("/api/positions")

    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 1
    delivery = body["items"][0]
    assert delivery["position_type"] == "DELIVERY"
    assert delivery["instrument_type"] == "EQUITY"
    assert delivery["symbol"] == "RELIANCE"
    assert delivery["quantity"] == "30"
    assert delivery["average_price"] == str(Decimal("42200") / Decimal("30"))
    assert delivery["invested_value"] == "42200"
    assert delivery["current_value"] == "42756.00"
    assert delivery["total_pnl"] == "556.00"
    assert delivery["day_pnl"] == "156.00"
    assert len(delivery["accounts"]) == 2
    assert body["summary"] == {
        "positions_count": 1,
        "unrealized_pnl": "556.00",
        "realized_pnl": "0",
        "total_pnl": "556.00",
        "day_pnl": "156.00",
        "unpriced_positions": 0,
    }

    kite_response = await seeded_client.get(
        "/api/positions", params={"position_type": "DELIVERY", "broker": "kite"}
    )

    kite_body = kite_response.json()
    assert len(kite_body["items"]) == 1
    kite_delivery = kite_body["items"][0]
    assert kite_delivery["quantity"] == "10"
    assert kite_delivery["average_price"] == "1400"
    assert kite_delivery["invested_value"] == "14000"
    assert kite_delivery["current_value"] == "14252.00"
    assert kite_delivery["total_pnl"] == "252.00"
    assert kite_delivery["day_pnl"] == "52.00"
    assert [account["broker"] for account in kite_delivery["accounts"]] == ["kite"]
    assert kite_body["summary"]["total_pnl"] == "252.00"


async def test_positions_exclude_zero_quantity_delivery_holdings(seeded_client) -> None:
    state = deps.get_state()
    async with state.session_factory() as db:
        account = (await db.execute(select(Account).where(Account.broker == "kite"))).scalar_one()
        security = SecurityRow(
            isin="INE000A01000",
            tradingsymbol="CLOSED",
            exchange="NSE",
            instrument_type="EQUITY",
        )
        db.add(security)
        await db.flush()
        db.add(
            HoldingRow(
                account_id=account.id,
                security_id=security.id,
                quantity=Decimal("0"),
                average_cost=Decimal("100"),
                last_price=Decimal("110"),
                prev_close=Decimal("108"),
            )
        )
        await db.commit()
    assert state.valuation is not None
    await state.valuation.load()

    response = await seeded_client.get(
        "/api/positions", params={"position_type": "DELIVERY"}
    )

    body = response.json()
    assert body["items"] == []
    assert body["summary"]["positions_count"] == 0


async def test_positions_merge_cnc_trades_into_delivery(seeded_client) -> None:
    state = deps.get_state()
    async with state.session_factory() as db:
        account = (await db.execute(select(Account).where(Account.broker == "kite"))).scalar_one()
        security = (
            await db.execute(select(SecurityRow).where(SecurityRow.tradingsymbol == "RELIANCE"))
        ).scalar_one()
        db.add(
            PositionRow(
                account_id=account.id,
                security_id=security.id,
                quantity=Decimal("10"),
                average_price=Decimal("1400"),
                last_price=Decimal("1425.20"),
                prev_close=Decimal("1420.00"),
                product="CNC",
                realized_pnl=Decimal("0"),
            )
        )
        await db.commit()
    assert state.positions is not None
    await state.positions.load()

    response = await seeded_client.get(
        "/api/positions", params={"position_type": "DELIVERY"}
    )

    body = response.json()
    assert [row["symbol"] for row in body["items"]] == ["RELIANCE"]
    delivery = body["items"][0]
    assert delivery["position_type"] == "DELIVERY"
    assert delivery["quantity"] == "10"
    assert delivery["invested_value"] == "14000"
    assert delivery["current_value"] == "14252.00"
    assert delivery["total_pnl"] == "252.00"
    assert delivery["day_pnl"] == "52.00"
    assert [account["quantity"] for account in delivery["accounts"]] == ["10"]


async def test_positions_returns_open_fno_with_backend_calculations(seeded_client) -> None:
    state = deps.get_state()
    async with state.session_factory() as db:
        account = (await db.execute(select(Account).where(Account.broker == "kite"))).scalar_one()
        future = SecurityRow(
            tradingsymbol="NIFTY26SEPFUT",
            exchange="NFO",
            instrument_type="FUTURES",
        )
        db.add(future)
        await db.flush()
        db.add(
            PositionRow(
                account_id=account.id,
                security_id=future.id,
                quantity=Decimal("-50"),
                average_price=Decimal("25000"),
                last_price=Decimal("24900"),
                prev_close=Decimal("24950"),
                product="NRML",
                realized_pnl=Decimal("250"),
            )
        )
        await db.commit()
    state = deps.get_state()
    assert state.positions is not None
    await state.positions.load()

    response = await seeded_client.get("/api/positions")
    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 1
    position = next(row for row in body["items"] if row["position_type"] == "FNO")
    assert position == {
        "id": position["id"],
        "security_id": future.id,
        "position_type": "FNO",
        "instrument_type": "FUTURES",
        "symbol": "NIFTY26SEPFUT",
        "company_name": None,
        "exchange": "NFO",
        "product": "NRML",
        "quantity": "-50",
        "average_price": "25000",
        "ltp": "24900",
        "invested_value": "-1250000",
        "current_value": "-1245000",
        "unrealized_pnl": "5000",
        "realized_pnl": "250",
        "total_pnl": "5250",
        "day_pnl": "2500",
        "stale": False,
        "accounts": [
            {
                "account_id": account.id,
                "account_name": "Personal",
                "broker": "kite",
                "quantity": "-50",
                "average_price": "25000",
                "invested_value": "-1250000",
            }
        ],
    }
    assert body["summary"] == {
        "positions_count": 1,
        "unrealized_pnl": "5000",
        "realized_pnl": "250",
        "total_pnl": "5250",
        "day_pnl": "2500",
        "unpriced_positions": 0,
    }

    fno_response = await seeded_client.get(
        "/api/positions", params={"position_type": "FNO"}
    )
    fno_body = fno_response.json()
    assert [row["symbol"] for row in fno_body["items"]] == ["NIFTY26SEPFUT"]
    assert fno_body["summary"] == {
        "positions_count": 1,
        "unrealized_pnl": "5000",
        "realized_pnl": "250",
        "total_pnl": "5250",
        "day_pnl": "2500",
        "unpriced_positions": 0,
    }


async def test_positions_include_and_filter_intraday_equity(seeded_client) -> None:
    state = deps.get_state()
    async with state.session_factory() as db:
        account = (await db.execute(select(Account).where(Account.broker == "kite"))).scalar_one()
        security = SecurityRow(
            isin="INE062A01020",
            tradingsymbol="SBIN",
            exchange="NSE",
            instrument_type="EQUITY",
            company_name="State Bank of India",
        )
        db.add(security)
        await db.flush()
        db.add(
            PositionRow(
                account_id=account.id,
                security_id=security.id,
                quantity=Decimal("10"),
                average_price=Decimal("500"),
                last_price=Decimal("510"),
                prev_close=Decimal("505"),
                product="MIS",
                realized_pnl=Decimal("25"),
            )
        )
        await db.commit()
    assert state.positions is not None
    await state.positions.load()

    response = await seeded_client.get(
        "/api/positions", params={"position_type": "INTRADAY"}
    )

    body = response.json()
    assert len(body["items"]) == 1
    intraday = body["items"][0]
    assert intraday["position_type"] == "INTRADAY"
    assert intraday["instrument_type"] == "EQUITY"
    assert intraday["symbol"] == "SBIN"
    assert intraday["product"] == "MIS"
    assert intraday["total_pnl"] == "125"
    assert body["summary"] == {
        "positions_count": 1,
        "unrealized_pnl": "100",
        "realized_pnl": "25",
        "total_pnl": "125",
        "day_pnl": "50",
        "unpriced_positions": 0,
    }

    search_response = await seeded_client.get("/api/positions", params={"q": "state bank"})
    assert [row["symbol"] for row in search_response.json()["items"]] == ["SBIN"]


async def test_accounts_listing(seeded_client) -> None:
    resp = await seeded_client.get("/api/accounts")
    assert resp.status_code == 200
    names = {a["nickname"] for a in resp.json()}
    assert names == {"Personal", "Trading"}


async def test_accounts_listing_marks_expired_session_for_reconnect(seeded_client) -> None:
    state = deps.get_state()
    async with state.session_factory() as db:
        account = (await db.execute(select(Account).where(Account.broker == "kite"))).scalar_one()
        account.token_expires_at = datetime.now(UTC) - timedelta(minutes=1)
        await db.commit()

    response = await seeded_client.get("/api/accounts")

    account_out = next(row for row in response.json() if row["broker"] == "kite")
    assert account_out["status"] == "needs_reconnect"
    async with state.session_factory() as db:
        stored = (await db.execute(select(Account).where(Account.broker == "kite"))).scalar_one()
        assert stored.status == "needs_reconnect"


async def test_live_price_refresh_coalesces_bursty_syncs(seeded_client, monkeypatch) -> None:
    state = deps.get_state()
    restart = AsyncMock()
    sleep_calls = 0

    async def trigger_another_refresh(_: float) -> None:
        nonlocal sleep_calls
        sleep_calls += 1
        if sleep_calls == 1:
            state.market_data_refresh_pending = True

    monkeypatch.setattr(account_routes, "_restart_angel_live_prices", restart)
    monkeypatch.setattr(account_routes.asyncio, "sleep", trigger_another_refresh)
    state.market_data_refresh_pending = True

    await account_routes._run_live_prices_refresh(state)

    restart.assert_awaited_once_with(state)


async def test_performance_range_filtering(seeded_client) -> None:
    resp = await seeded_client.get("/api/portfolio/performance", params={"range": "1M"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["has_history"] is True
    assert len(body["points"]) == 2


async def test_brokers_listing(seeded_client) -> None:
    resp = await seeded_client.get("/api/brokers")
    assert resp.status_code == 200
    kinds = {b["name"]: b["auth_kind"] for b in resp.json()}
    assert kinds == {
        "kite": "oauth_redirect",
        "angel_one": "automated_totp",
        "groww": "automated_totp",
        "upstox": "oauth_redirect",
    }


async def test_account_specific_kite_app_connects_and_reconnects_in_place(
    seeded_client, monkeypatch
) -> None:
    class FakeKiteAdapter:
        broker = BrokerName.KITE
        base_url = "https://api.kite.test"

        def __init__(self, api_key: str, api_secret: str) -> None:
            self.api_key = api_key
            self.api_secret = api_secret

        def login_url(self, state: str) -> str:
            return f"https://kite.test/login?api_key={self.api_key}&state={state}"

        async def exchange_token(self, callback_params) -> BrokerSession:
            return BrokerSession(access_token="token", broker_user_id="AB1234")

    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    secrets.reset_fernet_for_tests()
    monkeypatch.setattr(account_routes, "KiteAdapter", FakeKiteAdapter)

    connect = await seeded_client.post(
        "/api/accounts/connect",
        json={"broker": "kite", "api_key": "second-key", "api_secret": "second-secret"},
    )
    assert connect.status_code == 200
    oauth_state = connect.json()["state"]

    callback = await seeded_client.get(
        "/api/accounts/callback/kite",
        params={"state": oauth_state, "request_token": "request-token"},
    )
    assert callback.status_code == 200

    state = deps.get_state()
    async with state.session_factory() as db:
        account = (
            await db.execute(select(Account).where(Account.masked_account_id == "****1234"))
        ).scalars().all()[-1]
        credential = await db.get(BrokerCredential, account.id)
        assert credential is not None
        assert secrets.decrypt(credential.api_key_encrypted) == "second-key"
        assert secrets.decrypt(credential.api_secret_encrypted) == "second-secret"
        account_count = len((await db.execute(select(Account))).scalars().all())

    reconnect = await seeded_client.post(f"/api/accounts/{account.id}/reconnect")
    reconnect_state = reconnect.json()["state"]
    callback = await seeded_client.get(
        "/api/accounts/callback/kite",
        params={"state": reconnect_state, "request_token": "new-request-token"},
    )
    assert callback.status_code == 200
    async with state.session_factory() as db:
        assert len((await db.execute(select(Account))).scalars().all()) == account_count
    secrets.reset_fernet_for_tests()


async def test_angel_credentials_connect_directly_and_are_encrypted(
    seeded_client, monkeypatch
) -> None:
    class FakeAngelAdapter:
        broker = BrokerName.ANGEL_ONE
        base_url = "https://angel.test"

        def __init__(
            self,
            api_key: str,
            client_code: str,
            pin: str,
            totp_secret: str | None = None,
            totp_code: str | None = None,
            proxy_url: str | None = None,
        ) -> None:
            assert (api_key, client_code, pin, totp_secret) == (
                "angel-key",
                "A12345",
                "1234",
                "TOTPSECRET",
            )
            assert totp_code is None
            assert proxy_url is None

        def create_client(self):
            return AsyncClient(base_url=self.base_url)

        async def exchange_token(self, callback_params) -> BrokerSession:
            return BrokerSession(access_token="angel-token", broker_user_id="A12345")

        async def fetch_holdings(self, session, client):
            return []

        async def fetch_positions(self, session, client):
            return []

    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    secrets.reset_fernet_for_tests()
    monkeypatch.setattr(account_routes, "AngelOneBrokerAdapter", FakeAngelAdapter)

    response = await seeded_client.post(
        "/api/accounts/connect",
        json={
            "broker": "angel_one",
            "api_key": "angel-key",
            "client_code": "A12345",
            "pin": "1234",
            "totp_secret": "TOTP SECRET",
        },
    )
    assert response.status_code == 200
    assert response.json()["login_url"] == ""

    state = deps.get_state()
    async with state.session_factory() as db:
        account = (
            await db.execute(select(Account).where(Account.masked_account_id == "****2345"))
        ).scalar_one()
        credential = await db.get(BrokerCredential, account.id)
        assert credential is not None
        assert secrets.decrypt(credential.api_key_encrypted) == "angel-key"
        payload = json.loads(secrets.decrypt(credential.api_secret_encrypted))
        assert payload == {
            "client_code": "A12345",
            "pin": "1234",
            "totp_secret": "TOTPSECRET",
        }
    secrets.reset_fernet_for_tests()


async def test_angel_credentials_can_be_restored_to_existing_account(
    seeded_client, monkeypatch
) -> None:
    class FakeAngelAdapter:
        def __init__(self, **kwargs):
            pass

        async def exchange_token(self, callback_params):
            return BrokerSession(access_token="restored-token", broker_user_id="A5678")

    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    secrets.reset_fernet_for_tests()
    monkeypatch.setattr(account_routes, "AngelOneBrokerAdapter", FakeAngelAdapter)
    sync = AsyncMock()
    sync.return_value.status = "error"
    monkeypatch.setattr(account_routes, "sync_account", sync)
    state = deps.get_state()
    async with state.session_factory() as db:
        account = (
            await db.execute(select(Account).where(Account.broker == "angel_one"))
        ).scalar_one()
        account_id = account.id
        account.status = "needs_reconnect"
        db.add(BrokerCredential(
            account_id=account_id,
            broker="angel_one",
            api_key_encrypted="unusable-old-key",
            api_secret_encrypted="unusable-old-secret",
        ))
        await db.commit()
    try:
        for key in ("replacement-key", "updated-key"):
            response = await seeded_client.post("/api/accounts/connect", json={
                "broker": "angel_one",
                "account_id": account_id,
                "api_key": key,
                "client_code": "A5678",
                "pin": "1234",
                "totp_secret": "123456",
            })
            assert response.status_code == 200
        async with state.session_factory() as db:
            accounts = (await db.execute(select(Account))).scalars().all()
            assert len(accounts) == 2
            restored = await db.get(Account, account_id)
            assert restored.nickname == "Trading"
            assert restored.status == "connected"
            assert secrets.decrypt(restored.access_token_encrypted) == "restored-token"
            credential = await db.get(BrokerCredential, account_id)
            assert secrets.decrypt(credential.api_key_encrypted) == "updated-key"
            holdings = (await db.execute(
                select(HoldingRow).where(HoldingRow.account_id == account_id)
            )).scalars().all()
            assert len(holdings) == 1
            assert holdings[0].quantity == Decimal("40")
    finally:
        secrets.reset_fernet_for_tests()


async def test_restore_credentials_rejects_wrong_broker_or_missing_account(seeded_client) -> None:
    accounts = (await seeded_client.get("/api/accounts")).json()
    kite_id = next(account["id"] for account in accounts if account["broker"] == "kite")
    for account_id in (kite_id, "missing-account"):
        response = await seeded_client.post("/api/accounts/connect", json={
            "broker": "angel_one", "account_id": account_id,
        })
        assert response.status_code == 404


async def test_angel_current_otp_is_not_persisted(seeded_client, monkeypatch) -> None:
    class FakeAngelAdapter:
        broker = BrokerName.ANGEL_ONE
        base_url = "https://angel.test"

        def __init__(
            self,
            api_key: str,
            client_code: str,
            pin: str,
            totp_secret: str | None = None,
            totp_code: str | None = None,
            proxy_url: str | None = None,
        ) -> None:
            assert totp_secret is None
            assert totp_code == "123456"

        def create_client(self):
            return AsyncClient(base_url=self.base_url)

        async def exchange_token(self, callback_params) -> BrokerSession:
            return BrokerSession(access_token="angel-token", broker_user_id="A12345")

        async def fetch_holdings(self, session, client):
            return []

        async def fetch_positions(self, session, client):
            return []

    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    secrets.reset_fernet_for_tests()
    monkeypatch.setattr(account_routes, "AngelOneBrokerAdapter", FakeAngelAdapter)

    response = await seeded_client.post(
        "/api/accounts/connect",
        json={
            "broker": "angel_one",
            "api_key": "angel-key",
            "client_code": "A12345",
            "pin": "1234",
            "totp_secret": "123456",
        },
    )
    assert response.status_code == 200

    state = deps.get_state()
    async with state.session_factory() as db:
        account = (
            await db.execute(select(Account).where(Account.masked_account_id == "****2345"))
        ).scalar_one()
        credential = await db.get(BrokerCredential, account.id)
        assert credential is not None
        payload = json.loads(secrets.decrypt(credential.api_secret_encrypted))
        assert payload["totp_secret"] == ""
        assert "123456" not in secrets.decrypt(credential.api_secret_encrypted)
    secrets.reset_fernet_for_tests()


async def test_account_specific_upstox_app_uses_registered_callback(
    seeded_client, monkeypatch
) -> None:
    captured: dict[str, str] = {}

    class FakeUpstoxAdapter:
        broker = BrokerName.UPSTOX
        base_url = "https://upstox.test"

        def __init__(self, client_id: str, client_secret: str, redirect_uri: str) -> None:
            captured.update(
                client_id=client_id, client_secret=client_secret, redirect_uri=redirect_uri
            )

        def login_url(self, state: str) -> str:
            return f"https://upstox.test/login?state={state}"

    monkeypatch.setattr(account_routes, "UpstoxAdapter", FakeUpstoxAdapter)
    response = await seeded_client.post(
        "/api/accounts/connect",
        json={"broker": "upstox", "api_key": "upstox-key", "api_secret": "upstox-secret"},
    )

    assert response.status_code == 200
    assert captured == {
        "client_id": "upstox-key",
        "client_secret": "upstox-secret",
        "redirect_uri": "http://127.0.0.1:8000/api/accounts/callback/upstox",
    }


async def test_error_envelope_shape(seeded_client) -> None:
    resp = await seeded_client.patch("/api/accounts/does-not-exist", json={"nickname": "X"})
    assert resp.status_code == 404


async def test_disabling_account_hides_its_holdings(seeded_client) -> None:
    state = deps.get_state()
    async with state.session_factory() as db:
        account_ids = (await db.execute(select(Account.id))).scalars().all()

    for account_id in account_ids:
        resp = await seeded_client.patch(f"/api/accounts/{account_id}", json={"enabled": False})
        assert resp.status_code == 200
        assert resp.json()["enabled"] is False
        assert resp.json()["status"] == "disabled"
    assert (await seeded_client.get("/api/holdings")).json() == []

    resp = await seeded_client.patch(f"/api/accounts/{account_ids[0]}", json={"enabled": True})
    assert resp.json()["enabled"] is True
    assert resp.json()["status"] != "disabled"
    assert (await seeded_client.get("/api/holdings")).json() != []
