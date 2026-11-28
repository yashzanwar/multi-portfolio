"""Unattended login: Zerodha browser login and Upstox token-request webhook."""

from unittest.mock import AsyncMock

import cv2
import numpy as np
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.api import deps
from app.api.routes import accounts as account_routes
from app.brokers.base import BrokerProfile, BrokerSession
from app.brokers.kite import KiteAdapter
from app.brokers.upstox import UpstoxAdapter
from app.db.models import Account, BrokerLoginCredential
from app.security import secrets
from app.security.totp_qr import totp_secret_from_qr
from app.services import auto_login
from app.services.sync import SyncOutcome
from tests.api.test_api import seeded_client  # noqa: F401 - fixture

SECRET = "JBSWY3DPEHPK3PXP"


@pytest.fixture
def encryption(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    secrets.reset_fernet_for_tests()
    yield
    secrets.reset_fernet_for_tests()


@pytest.fixture
def no_sync(monkeypatch):
    fake = AsyncMock(
        return_value=SyncOutcome(account_id="", account_name="", broker="", status="ok")
    )
    monkeypatch.setattr(account_routes, "sync_account", fake)
    monkeypatch.setattr(auto_login, "sync_account", fake)
    return fake


def _qr_png(text: str) -> bytes:
    matrix = cv2.QRCodeEncoder.create().encode(text)
    big = cv2.resize(matrix, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
    padded = cv2.copyMakeBorder(big, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255)
    ok, png = cv2.imencode(".png", padded.astype(np.uint8))
    assert ok
    return png.tobytes()


def test_totp_secret_from_qr_image() -> None:
    png = _qr_png(f"otpauth://totp/Kite:AB1234?secret={SECRET}&issuer=Kite")
    assert totp_secret_from_qr(png) == SECRET


async def test_kite_password_connect_logs_in_and_stores_encrypted_login(
    seeded_client, encryption, no_sync, monkeypatch  # noqa: F811
) -> None:
    browser = AsyncMock(return_value={"request_token": "rt", "status": "success"})
    monkeypatch.setattr(auto_login, "kite_browser_login", browser)
    exchange = AsyncMock(return_value=BrokerSession(access_token="t", broker_user_id="ZX9876"))
    monkeypatch.setattr(KiteAdapter, "exchange_token", exchange)

    resp = await seeded_client.post(
        "/api/accounts/connect",
        json={
            "broker": "kite",
            "api_key": "k",
            "api_secret": "s",
            "user_id": "ZX9876",
            "password": "pw",
            "totp_secret": SECRET,
        },
    )

    assert resp.status_code == 200, resp.text
    assert resp.json() == {"login_url": "", "state": "ok"}
    _, user_id, password, totp = browser.await_args.args
    assert (user_id, password, totp) == ("ZX9876", "pw", SECRET)
    exchange.assert_awaited_once_with({"request_token": "rt", "status": "success"})

    state = deps.get_state()
    async with state.session_factory() as db:
        account = (
            await db.execute(select(Account).where(Account.masked_account_id == "****9876"))
        ).scalar_one()
        creds = await db.get(BrokerLoginCredential, account.id)
    assert creds is not None
    assert creds.password_encrypted != "pw"
    assert secrets.decrypt(creds.password_encrypted) == "pw"

    # Reconnect now logs in unattended instead of returning a login URL.
    browser.reset_mock()
    reconnect = await seeded_client.post(f"/api/accounts/{account.id}/reconnect")
    assert reconnect.json() == {"login_url": "", "state": "ok"}
    browser.assert_awaited_once()


async def test_upstox_password_connect_uses_mobile_pin_and_totp(
    seeded_client, encryption, no_sync, monkeypatch  # noqa: F811
) -> None:
    browser = AsyncMock(return_value={"code": "auth-code", "state": "x"})
    monkeypatch.setattr(auto_login, "upstox_browser_login", browser)
    exchange = AsyncMock(return_value=BrokerSession(access_token="t", broker_user_id="UP4321"))
    monkeypatch.setattr(UpstoxAdapter, "exchange_token", exchange)

    resp = await seeded_client.post(
        "/api/accounts/connect",
        json={
            "broker": "upstox",
            "api_key": "cid",
            "api_secret": "cs",
            "user_id": "9876543210",
            "password": "123456",
            "totp_secret": SECRET,
        },
    )

    assert resp.status_code == 200, resp.text
    _, redirect_uri, mobile, pin, totp = browser.await_args.args
    assert redirect_uri.endswith("/api/accounts/callback/upstox")
    assert (mobile, pin, totp) == ("9876543210", "123456", SECRET)
    exchange.assert_awaited_once_with({"code": "auth-code", "state": "x"})

    state = deps.get_state()
    async with state.session_factory() as db:
        account = (
            await db.execute(select(Account).where(Account.masked_account_id == "****4321"))
        ).scalar_one()
        creds = await db.get(BrokerLoginCredential, account.id)
    assert creds is not None and creds.broker == "upstox"


def test_upstox_callback_matcher_ignores_login_dialog() -> None:
    from app.brokers.upstox_login import _is_callback

    matches = _is_callback("http://127.0.0.1:8000/api/accounts/callback/upstox")
    assert matches("http://127.0.0.1:8000/api/accounts/callback/upstox?code=abc&state=s")
    assert not matches(
        "https://api.upstox.com/v2/login/authorization/dialog?response_type=code&redirect_uri="
        "http://127.0.0.1:8000/api/accounts/callback/upstox"
    )


async def test_ensure_sessions_relogs_only_expired_accounts_with_saved_login(
    seeded_client, encryption, monkeypatch  # noqa: F811
) -> None:
    from datetime import UTC, datetime, timedelta

    state = deps.get_state()
    past, future = datetime.now(UTC) - timedelta(hours=1), datetime.now(UTC) + timedelta(hours=5)
    async with state.session_factory() as db:
        expired = Account(broker="kite", nickname="E", masked_account_id="****0001",
                          status="connected", token_expires_at=past)
        fresh = Account(broker="kite", nickname="F", masked_account_id="****0002",
                        status="connected", token_expires_at=future)
        no_login = Account(broker="kite", nickname="N", masked_account_id="****0003",
                           status="needs_reconnect", token_expires_at=past)
        db.add_all([expired, fresh, no_login])
        await db.commit()
    for acc in (expired, fresh):
        await auto_login.save_browser_login(state, acc.id, "kite", "u", "p", SECRET)

    login = AsyncMock(side_effect=[RuntimeError("boom")])
    monkeypatch.setattr(auto_login, "browser_auto_login", login)
    auto_login._next_attempt.clear()

    await auto_login.ensure_sessions(state)
    login.assert_awaited_once_with(state, expired.id)

    # A failure backs off instead of retrying on every check.
    await auto_login.ensure_sessions(state)
    login.assert_awaited_once()
    auto_login._next_attempt.clear()


async def test_upstox_webhook_stores_verified_token(
    seeded_client, encryption, no_sync, monkeypatch  # noqa: F811
) -> None:
    state = deps.get_state()
    async with state.session_factory() as db:
        account = Account(broker="upstox", nickname="Up", masked_account_id="****4321")
        db.add(account)
        await db.commit()
    state.account_adapters[account.id] = UpstoxAdapter("cid", "csecret", "http://cb")
    profile = AsyncMock(return_value=BrokerProfile(broker_user_id="AB4321", user_name="Y"))
    monkeypatch.setattr(UpstoxAdapter, "fetch_profile", profile)

    resp = await seeded_client.post(
        "/api/accounts/webhook/upstox",
        headers={"host": "my-tunnel.example.com"},
        json={
            "client_id": "cid",
            "user_id": "AB4321",
            "access_token": "fresh-token",
            "token_type": "Bearer",
            "expires_at": "1731448800000",
            "issued_at": "1731412800000",
            "message_type": "access_token",
        },
    )

    assert resp.status_code == 200, resp.text
    async with state.session_factory() as db:
        stored = await db.get(Account, account.id)
    assert stored is not None
    assert stored.status == "connected"
    assert secrets.decrypt(stored.access_token_encrypted) == "fresh-token"


async def test_upstox_webhook_rejects_unknown_app(seeded_client, encryption) -> None:  # noqa: F811
    resp = await seeded_client.post(
        "/api/accounts/webhook/upstox",
        json={"client_id": "nope", "access_token": "x", "message_type": "access_token"},
    )
    assert resp.status_code == 502


async def test_other_routes_still_local_only(seeded_client) -> None:  # noqa: F811
    resp = await seeded_client.get("/api/accounts", headers={"host": "my-tunnel.example.com"})
    assert resp.status_code == 403


async def test_switched_off_angel_still_logs_in_daily_for_prices(
    seeded_client, encryption, monkeypatch  # noqa: F811
) -> None:
    from datetime import UTC, datetime, timedelta

    from app.services.account_service import can_feed_prices

    state = deps.get_state()
    past = datetime.now(UTC) - timedelta(hours=1)
    async with state.session_factory() as db:
        angel = Account(broker="angel_one", nickname="A", masked_account_id="****0009",
                        status="disabled", enabled=False, token_expires_at=past)
        kite = Account(broker="kite", nickname="K", masked_account_id="****0008",
                       status="disabled", enabled=False, token_expires_at=past)
        db.add_all([angel, kite])
        await db.commit()
    await auto_login.save_browser_login(state, kite.id, "kite", "u", "p", SECRET)

    adapter = AsyncMock()
    adapter.can_auto_login = True
    monkeypatch.setattr(auto_login, "AngelOneBrokerAdapter", type(adapter))
    state.account_adapters[angel.id] = adapter
    adapter.exchange_token.return_value = BrokerSession(
        access_token="jwt", feed_token="feed", expires_at=datetime.now(UTC) + timedelta(hours=5)
    )
    refresh = AsyncMock()
    monkeypatch.setattr(account_routes, "_restart_angel_live_prices", refresh)
    browser = AsyncMock()
    monkeypatch.setattr(auto_login, "browser_auto_login", browser)
    sync = AsyncMock()
    monkeypatch.setattr(auto_login, "sync_account", sync)
    auto_login._next_attempt.clear()

    await auto_login.ensure_sessions(state)

    adapter.exchange_token.assert_awaited_once()
    browser.assert_not_awaited()  # other switched-off brokers stay logged out
    sync.assert_not_awaited()  # its holdings stay hidden
    async with state.session_factory() as db:
        stored = await db.get(Account, angel.id)
    assert stored.status == "disabled"
    assert can_feed_prices(stored)
    state.account_adapters.pop(angel.id)
    auto_login._next_attempt.clear()
