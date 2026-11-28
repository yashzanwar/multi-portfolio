"""Unattended daily logins: Zerodha and Upstox via headless browser (password/PIN +
TOTP), Angel One via its TOTP login API. Upstox's official approve-in-app token
request (token arrives by webhook) is kept as an alternative."""

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from typing import Any

from sqlalchemy import or_, select

from app.api.deps import AppState
from app.brokers.angel_one import AngelOneBrokerAdapter
from app.brokers.base import BrokerAdapter
from app.brokers.errors import AuthenticationExpiredError, BrokerError
from app.brokers.groww import GrowwAdapter
from app.brokers.kite import KiteAdapter
from app.brokers.kite_login import kite_browser_login
from app.brokers.upstox import UpstoxAdapter
from app.brokers.upstox_login import upstox_browser_login
from app.db.models import Account, BrokerLoginCredential
from app.logging import get_logger
from app.security.secrets import decrypt, encrypt
from app.services.account_service import store_session
from app.services.sync import sync_account

log = get_logger(__name__)
BROWSER_LOGIN_BROKERS = ("kite", "upstox")


async def save_browser_login(
    state: AppState,
    account_id: str,
    broker: str,
    user_id: str,
    password: str,
    totp_secret: str,
) -> None:
    """user_id/password are the Zerodha user ID + password, or Upstox mobile + PIN."""
    async with state.session_factory() as db:
        await db.merge(
            BrokerLoginCredential(
                account_id=account_id,
                broker=broker,
                user_id_encrypted=encrypt(user_id),
                password_encrypted=encrypt(password),
                totp_secret_encrypted=encrypt(totp_secret),
            )
        )
        await db.commit()


async def has_browser_login(state: AppState, account_id: str) -> bool:
    async with state.session_factory() as db:
        return await db.get(BrokerLoginCredential, account_id) is not None


async def browser_login_params(
    adapter: BrokerAdapter, user_id: str, password: str, totp_secret: str
) -> dict[str, str]:
    # Unregistered state: if the redirect reaches the callback route it is rejected
    # there, so only this flow exchanges the single-use token/code.
    login_url = adapter.login_url(token_urlsafe(32))
    if isinstance(adapter, KiteAdapter):
        return await kite_browser_login(login_url, user_id, password, totp_secret)
    if isinstance(adapter, UpstoxAdapter):
        return await upstox_browser_login(
            login_url, adapter.redirect_uri, user_id, password, totp_secret
        )
    raise BrokerError("Auto-login is not supported for this broker.", broker=adapter.broker)


async def browser_auto_login(state: AppState, account_id: str) -> str:
    """Log in with stored web-login credentials, store the session and sync."""
    async with state.session_factory() as db:
        account = await db.get(Account, account_id)
        creds = await db.get(BrokerLoginCredential, account_id)
    if account is None or creds is None:
        raise AuthenticationExpiredError("No saved login for this account.")
    adapter = state.account_adapters.get(account_id) or state.adapters.get(account.broker)
    if adapter is None:
        raise BrokerError("Broker API app is not configured for this account.",
                          broker=account.broker)

    params = await browser_login_params(
        adapter,
        decrypt(creds.user_id_encrypted),
        decrypt(creds.password_encrypted),
        decrypt(creds.totp_secret_encrypted),
    )
    session = await adapter.exchange_token(params)
    async with state.session_factory() as db:
        stored = await db.get(Account, account_id)
        if stored is None:
            raise AuthenticationExpiredError("Account was removed.", broker=account.broker)
        store_session(stored, session)
        await db.commit()
        account = stored
    state.account_adapters[account_id] = adapter
    outcome = await sync_account(account, adapter, state.session_factory)
    await _reload(state)
    log.info("autologin.browser", broker=account.broker, account=account.masked_account_id,
             sync=outcome.status)
    return outcome.status


def _upstox_adapter(state: AppState, account: Account) -> UpstoxAdapter:
    adapter = state.account_adapters.get(account.id) or state.adapters.get("upstox")
    if not isinstance(adapter, UpstoxAdapter):
        raise BrokerError("Upstox API app is not configured for this account.", broker="upstox")
    return adapter


async def request_upstox_token(state: AppState, account_id: str) -> str | None:
    async with state.session_factory() as db:
        account = await db.get(Account, account_id)
    if account is None:
        raise AuthenticationExpiredError("Account not found.", broker="upstox")
    expiry = await _upstox_adapter(state, account).request_access_token()
    log.info("autologin.upstox_requested", account=account.masked_account_id)
    return expiry.isoformat() if expiry else None


async def handle_upstox_webhook(state: AppState, payload: Mapping[str, Any]) -> str:
    """Accept a token only for a known app, and only if Upstox accepts it."""
    session = UpstoxAdapter.session_from_webhook(payload)
    client_id = str(payload.get("client_id") or "")
    async with state.session_factory() as db:
        accounts = (
            await db.execute(select(Account).where(Account.broker == "upstox"))
        ).scalars().all()
    matches = [
        a for a in accounts
        if (adapter := state.account_adapters.get(a.id) or state.adapters.get("upstox"))
        and isinstance(adapter, UpstoxAdapter)
        and adapter.client_id == client_id
    ]
    if not matches:
        raise BrokerError("Webhook is for an unknown Upstox app.", broker="upstox")
    adapter = _upstox_adapter(state, matches[0])
    profile = await adapter.fetch_profile(session)  # proves the token is genuine
    account = next(
        (a for a in matches if profile.broker_user_id and a.masked_account_id
         and a.masked_account_id[-4:] == profile.broker_user_id[-4:]),
        matches[0],
    )
    session = session.model_copy(update={"broker_user_id": profile.broker_user_id})
    async with state.session_factory() as db:
        stored = await db.get(Account, account.id)
        if stored is None:
            raise BrokerError("Account was removed.", broker="upstox")
        store_session(stored, session)
        await db.commit()
        account = stored
    outcome = await sync_account(account, adapter, state.session_factory)
    await _reload(state)
    log.info("autologin.upstox", account=account.masked_account_id, sync=outcome.status)
    return outcome.status


async def angel_auto_login(state: AppState, account_id: str) -> str:
    async with state.session_factory() as db:
        account = await db.get(Account, account_id)
    adapter = state.account_adapters.get(account_id) or state.adapters.get("angel_one")
    if account is None or not isinstance(adapter, AngelOneBrokerAdapter):
        raise BrokerError("Angel One is not configured for this account.", broker="angel_one")
    if not adapter.can_auto_login:
        raise AuthenticationExpiredError(
            "Save the Angel One TOTP setup key to enable daily login.", broker="angel_one"
        )
    session = await adapter.exchange_token({})
    async with state.session_factory() as db:
        stored = await db.get(Account, account_id)
        if stored is None:
            raise BrokerError("Account was removed.", broker="angel_one")
        store_session(stored, session)
        await db.commit()
        account = stored
    _refresh_price_feed()
    if not account.enabled:
        log.info("autologin.angel", account=account.masked_account_id, sync="skipped_disabled")
        return "ok"
    outcome = await sync_account(account, adapter, state.session_factory)
    await _reload(state)
    log.info("autologin.angel", account=account.masked_account_id, sync=outcome.status)
    return outcome.status


def _refresh_price_feed() -> None:
    # Restart the Angel price feed on the new session; imported here to avoid a cycle.
    from app.api.deps import get_state
    from app.api.routes.accounts import _schedule_angel_live_prices_refresh

    _schedule_angel_live_prices_refresh(get_state())


async def groww_auto_login(state: AppState, account_id: str) -> str:
    async with state.session_factory() as db:
        account = await db.get(Account, account_id)
    adapter = state.account_adapters.get(account_id)
    if account is None or not isinstance(adapter, GrowwAdapter):
        raise BrokerError("Groww API key is not configured for this account.", broker="groww")
    session = await adapter.exchange_token({})
    async with state.session_factory() as db:
        stored = await db.get(Account, account_id)
        if stored is None:
            raise BrokerError("Account was removed.", broker="groww")
        store_session(stored, session)
        await db.commit()
        account = stored
    outcome = await sync_account(account, adapter, state.session_factory)
    await _reload(state)
    log.info("autologin.groww", account=account.masked_account_id, sync=outcome.status)
    return outcome.status


RETRY_AFTER_FAILURE = timedelta(hours=1)
_next_attempt: dict[str, datetime] = {}
_run_lock = asyncio.Lock()


def _session_expired(account: Account, now: datetime) -> bool:
    if account.status == "needs_reconnect" or account.token_expires_at is None:
        return True
    return account.token_expires_at.replace(tzinfo=UTC) <= now


def _can_auto_login(state: AppState, account: Account, login_ids: set[str]) -> bool:
    if account.broker in BROWSER_LOGIN_BROKERS:
        return account.id in login_ids
    if account.broker == "angel_one":
        adapter = state.account_adapters.get(account.id) or state.adapters.get("angel_one")
        return isinstance(adapter, AngelOneBrokerAdapter) and adapter.can_auto_login
    if account.broker == "groww":
        return isinstance(state.account_adapters.get(account.id), GrowwAdapter)
    return False


async def ensure_sessions(state: AppState) -> None:
    """Log in every enabled account whose session has expired and that has saved
    login details. Runs at startup and every few minutes, so a Mac that was off or
    asleep catches up as soon as the app is running again."""
    if _run_lock.locked():
        return
    async with _run_lock:
        now = datetime.now(UTC)
        async with state.session_factory() as db:
            accounts = (
                await db.execute(
                    select(Account).where(
                        or_(Account.enabled.is_(True), Account.broker == "angel_one")
                    )
                )
            ).scalars().all()
            login_ids = set(
                (await db.execute(select(BrokerLoginCredential.account_id))).scalars().all()
            )
        for account in accounts:
            if not _session_expired(account, now) or not _can_auto_login(
                state, account, login_ids
            ):
                continue
            if _next_attempt.get(account.id, now) > now:
                continue
            try:
                if account.broker == "angel_one":
                    await angel_auto_login(state, account.id)
                elif account.broker == "groww":
                    await groww_auto_login(state, account.id)
                else:
                    await browser_auto_login(state, account.id)
                _next_attempt.pop(account.id, None)
            except BaseException as exc:
                task = asyncio.current_task()
                if not isinstance(exc, Exception) and (
                    not isinstance(exc, asyncio.CancelledError)
                    or (task is not None and task.cancelling())
                ):
                    raise
                _next_attempt[account.id] = now + RETRY_AFTER_FAILURE
                log.warning(
                    "autologin.failed",
                    broker=account.broker,
                    account=account.masked_account_id,
                    detail=getattr(exc, "message", str(exc))[:200],
                    retry_at=_next_attempt[account.id].isoformat(),
                )


async def _reload(state: AppState) -> None:
    if state.valuation is not None:
        await state.valuation.load()
    if state.positions is not None:
        await state.positions.load()
