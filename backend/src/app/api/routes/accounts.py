"""Account routes: list, connect, callback, sync, reconnect, patch, delete."""

import asyncio
import json
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AppState, get_state
from app.api.schemas import (
    AccountConnectRequest,
    AccountConnectResponse,
    AccountOut,
    AccountPatchRequest,
    AccountReconnectRequest,
    BrowserLoginCredentialsRequest,
)
from app.api.websocket import broadcast
from app.brokers.angel_one import (
    AngelOneBrokerAdapter,
    normalize_totp_code,
    normalize_totp_secret,
)
from app.brokers.base import BrokerAdapter, BrokerSession
from app.brokers.errors import AuthenticationExpiredError
from app.brokers.groww import GrowwAdapter
from app.brokers.groww import normalize_totp_secret as groww_totp_secret
from app.brokers.kite import KiteAdapter
from app.brokers.upstox import UpstoxAdapter
from app.config import broker_callback_url, get_settings
from app.db.models import (
    Account,
    BrokerCredential,
    BrokerLoginCredential,
    HoldingRow,
    PositionRow,
    SyncRun,
)
from app.logging import get_logger
from app.security.secrets import encrypt, mask_account_id
from app.security.totp_qr import totp_secret_from_qr
from app.services.account_service import (
    can_feed_prices,
    consume_state,
    decrypt_session,
    issue_state,
    session_needs_reconnect,
    store_session,
)
from app.services.auto_login import (
    BROWSER_LOGIN_BROKERS,
    browser_auto_login,
    browser_login_params,
    handle_upstox_webhook,
    has_browser_login,
    request_upstox_token,
    save_browser_login,
)
from app.services.live_prices import start_angel_live_prices, stop_live_prices
from app.services.sync import sync_account

log = get_logger(__name__)
router = APIRouter(prefix="/api/accounts", tags=["accounts"])
ACCOUNT_NOT_FOUND = "Account not found."
TOTP_API_BROKERS = ("angel_one", "groww")


async def _restart_angel_live_prices(
    state: AppState,
    adapter: AngelOneBrokerAdapter | None = None,
    session: BrokerSession | None = None,
) -> None:
    if state.valuation is None or state.positions is None:
        return
    async with state.market_data_lock:
        await stop_live_prices(state.market_data, state.market_data_task)
        state.market_data = None
        state.market_data_task = None
        if adapter is None or session is None:
            async with state.session_factory() as db:
                angel_accounts = (
                    await db.execute(
                        select(Account)
                        .where(Account.broker == "angel_one")
                        .order_by(Account.enabled.desc(), Account.created_at)
                    )
                ).scalars().all()
            angel_account = next((a for a in angel_accounts if can_feed_prices(a)), None)
            if angel_account is None:
                broadcast({"type": "market_data_status", "connected": False})
                return
            candidate = state.account_adapters.get(angel_account.id) or state.adapters.get(
                "angel_one"
            )
            if not isinstance(candidate, AngelOneBrokerAdapter):
                return
            adapter = candidate
            try:
                session = decrypt_session(angel_account)
            except AuthenticationExpiredError:
                broadcast({"type": "market_data_status", "connected": False})
                return
        if not session.feed_token:
            return
        state.market_data, state.market_data_task = await start_angel_live_prices(
            state.session_factory,
            state.valuation,
            state.positions,
            adapter,
            session,
            on_status=lambda connected: broadcast(
                {"type": "market_data_status", "connected": connected}
            ),
            on_update=broadcast,
        )


def _schedule_angel_live_prices_refresh(state: AppState) -> None:
    state.market_data_refresh_pending = True
    if state.market_data_refresh_task and not state.market_data_refresh_task.done():
        return
    state.market_data_refresh_task = asyncio.create_task(_run_live_prices_refresh(state))


async def _run_live_prices_refresh(state: AppState) -> None:
    try:
        while True:
            state.market_data_refresh_pending = False
            await asyncio.sleep(0.25)
            if state.market_data_refresh_pending:
                continue
            await _restart_angel_live_prices(state)
            return
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        log.warning("market_data.refresh_failed", detail=str(exc)[:200])
    finally:
        state.market_data_refresh_task = None
        if state.market_data_refresh_pending:
            _schedule_angel_live_prices_refresh(state)


def _connection_adapter(
    req: AccountConnectRequest, default_adapter: BrokerAdapter | None
) -> tuple[BrokerAdapter | None, tuple[str, str] | None]:
    if req.broker == "groww":
        if not req.api_key or not req.totp_secret:
            raise HTTPException(400, "Groww API key and TOTP secret are required.")
        groww_secret = groww_totp_secret(req.totp_secret)
        return GrowwAdapter(req.api_key, groww_secret), (req.api_key.strip(), groww_secret)
    angel_fields = (req.client_code, req.pin, req.totp_secret) if req.broker == "angel_one" else ()
    supplied = any((req.api_key, req.api_secret, *angel_fields))
    if not supplied:
        return default_adapter, None
    if req.broker in ("kite", "upstox"):
        if not req.api_key or not req.api_secret:
            raise HTTPException(400, "Both API key and API secret are required.")
        if req.broker == "kite":
            return KiteAdapter(req.api_key, req.api_secret), (req.api_key, req.api_secret)
        return UpstoxAdapter(
            req.api_key,
            req.api_secret,
            broker_callback_url(get_settings(), "upstox"),
        ), (req.api_key, req.api_secret)
    if not all((req.api_key, req.client_code, req.pin, req.totp_secret)):
        raise HTTPException(
            400, "Angel One API key, client code, PIN, and TOTP secret are required."
        )
    totp_value = req.totp_secret.strip()
    totp_code = normalize_totp_code(totp_value) if totp_value.isdigit() else None
    totp_secret = None if totp_code else normalize_totp_secret(totp_value)
    adapter = AngelOneBrokerAdapter(
        api_key=req.api_key,
        client_code=req.client_code,
        pin=req.pin,
        totp_secret=totp_secret,
        totp_code=totp_code,
        proxy_url=get_settings().angel_proxy_url or None,
    )
    encoded_credentials = json.dumps(
        {"client_code": req.client_code, "pin": req.pin, "totp_secret": totp_secret or ""}
    )
    return adapter, (req.api_key, encoded_credentials)


async def _existing_account(
    db: AsyncSession, broker: str, session: BrokerSession
) -> Account | None:
    """The same Groww login connected again updates its account instead of duplicating."""
    if broker != "groww" or not session.broker_user_id:
        return None
    masked = mask_account_id(session.broker_user_id)
    return (
        await db.execute(
            select(Account)
            .where(Account.broker == broker, Account.masked_account_id == masked)
            .order_by(Account.created_at)
        )
    ).scalars().first()


@router.get("")
async def list_accounts() -> list[AccountOut]:
    state = get_state()
    async with state.session_factory() as db:
        accounts = (await db.execute(select(Account).order_by(Account.created_at))).scalars().all()
        expired = [account for account in accounts if session_needs_reconnect(account)]
        for account in expired:
            account.status = "needs_reconnect"
        if expired:
            await db.commit()
    return [
        AccountOut(
            id=a.id,
            broker=a.broker,
            nickname=a.nickname,
            masked_account_id=a.masked_account_id,
            status=a.status,
            last_sync_at=a.last_sync_at,
            enabled=a.enabled,
        )
        for a in accounts
    ]


@router.post("/connect")
async def connect_account(req: AccountConnectRequest) -> AccountConnectResponse:
    state = get_state()
    if req.account_id:
        async with state.session_factory() as db:
            existing = await db.get(Account, req.account_id)
            if existing is None or existing.broker != req.broker:
                raise HTTPException(404, ACCOUNT_NOT_FOUND)
    adapter, api_credentials = _connection_adapter(
        req, state.adapters.get(req.broker)
    )
    if adapter is None:
        raise HTTPException(400, f"Broker '{req.broker}' is not configured.")

    if req.broker in BROWSER_LOGIN_BROKERS and req.password:
        return await _connect_with_browser_login(state, req, adapter, api_credentials)

    if req.broker in TOTP_API_BROKERS:
        session = await adapter.exchange_token({})
        async with state.session_factory() as db:
            if req.account_id:
                account = await db.get(Account, req.account_id)
                if account is None or account.broker != req.broker:
                    raise HTTPException(404, ACCOUNT_NOT_FOUND)
            else:
                account = await _existing_account(db, req.broker, session)
                if account is None:
                    account = Account(broker=req.broker, nickname="", masked_account_id="")
                    db.add(account)
            store_session(account, session)
            if not account.nickname:
                label = "Angel One" if req.broker == "angel_one" else "Groww"
                account.nickname = f"{label} {account.masked_account_id}".strip()
            await db.flush()
            if api_credentials:
                api_key, api_secret = api_credentials
                await db.merge(
                    BrokerCredential(
                        account_id=account.id,
                        broker=req.broker,
                        api_key_encrypted=encrypt(api_key),
                        api_secret_encrypted=encrypt(api_secret),
                    )
                )
            await db.commit()
        state.account_adapters[account.id] = adapter
        outcome = await sync_account(account, adapter, state.session_factory)
        await _reload_portfolio_state(state)
        if outcome.status == "ok" and isinstance(adapter, AngelOneBrokerAdapter):
            await _restart_angel_live_prices(state, adapter, session)
        elif outcome.status == "ok":
            _schedule_angel_live_prices_refresh(state)
        return AccountConnectResponse(login_url="", state="")

    oauth_state = issue_state(
        req.broker, adapter=adapter, api_credentials=api_credentials, account_id=req.account_id
    )
    login_url = adapter.login_url(oauth_state)
    return AccountConnectResponse(login_url=login_url, state=oauth_state)


@router.get("/callback/{broker}", response_class=HTMLResponse)
async def broker_callback(broker: str, request: Request) -> HTMLResponse:
    state = get_state()
    params = dict(request.query_params)
    oauth_state = params.pop("state", "")
    # Kite passes state back inside redirect_params as "state=<value>".
    redirect_params = params.pop("redirect_params", "")
    if not oauth_state and "state=" in redirect_params:
        oauth_state = redirect_params.split("state=", 1)[1].split("&", 1)[0]

    pending = consume_state(oauth_state)
    if pending is None or pending.broker != broker:
        raise HTTPException(400, "Invalid or expired authorization state. Start again.")

    adapter = pending.adapter or state.adapters.get(broker)
    if adapter is None:
        raise HTTPException(400, f"Broker '{broker}' is not configured.")

    session = await adapter.exchange_token(params)
    account_id, masked = await _persist_oauth_account(
        state, broker, adapter, session, pending.account_id, pending.api_credentials
    )

    # Kick off an initial sync in the background path: caller polls status.
    log.info("account.connected", broker=broker, account=masked)
    return HTMLResponse(
        f"""<!doctype html><html><body style="font-family:system-ui;background:#F6F5F2">
        <p>Account connected. You can close this tab and return to the dashboard.</p>
        <script>window.opener && window.opener.postMessage(
          {{type:"account-connected", accountId:"{account_id}"}}, "*");</script>
        </body></html>"""
    )


async def _persist_oauth_account(
    state: AppState,
    broker: str,
    adapter: BrokerAdapter,
    session: BrokerSession,
    account_id: str | None,
    api_credentials: tuple[str, str] | None,
) -> tuple[str, str]:
    async with state.session_factory() as db:
        if account_id:
            account = await db.get(Account, account_id)
            if account is None or account.broker != broker:
                raise HTTPException(404, ACCOUNT_NOT_FOUND)
        else:
            # Same broker login connected again -> update it instead of duplicating.
            masked = mask_account_id(session.broker_user_id) if session.broker_user_id else ""
            account = (
                await db.execute(
                    select(Account).where(
                        Account.broker == broker, Account.masked_account_id == masked
                    ).order_by(Account.created_at)
                )
            ).scalars().first() if masked else None
            if account is None:
                account = Account(broker=broker, nickname="", masked_account_id="")
                db.add(account)
        store_session(account, session)
        if not account.nickname:
            account.nickname = f"{broker.title()} {account.masked_account_id}"
        await db.flush()
        if api_credentials:
            api_key, api_secret = api_credentials
            await db.merge(
                BrokerCredential(
                    account_id=account.id,
                    broker=broker,
                    api_key_encrypted=encrypt(api_key),
                    api_secret_encrypted=encrypt(api_secret),
                )
            )
        await db.commit()
    state.account_adapters[account.id] = adapter
    return account.id, account.masked_account_id


def _resolve_totp_secret(secret: str | None, qr_image: str | None, broker: str) -> str:
    if qr_image:
        return totp_secret_from_qr(qr_image, broker=broker)
    if not secret:
        raise HTTPException(400, "Provide the TOTP setup key or the 2FA QR image.")
    return normalize_totp_secret(secret)


async def _connect_with_browser_login(
    state: AppState,
    req: AccountConnectRequest,
    adapter: BrokerAdapter,
    api_credentials: tuple[str, str] | None,
) -> AccountConnectResponse:
    if not req.user_id or not req.password:
        raise HTTPException(400, "Login ID and password/PIN are required for auto-login.")
    totp_secret = _resolve_totp_secret(req.totp_secret, req.totp_qr_image, req.broker)
    params = await browser_login_params(adapter, req.user_id, req.password, totp_secret)
    session = await adapter.exchange_token(params)
    account_id, _ = await _persist_oauth_account(
        state, req.broker, adapter, session, req.account_id, api_credentials
    )
    await save_browser_login(
        state, account_id, req.broker, req.user_id, req.password, totp_secret
    )
    async with state.session_factory() as db:
        account = await db.get(Account, account_id)
    if account is None:
        raise HTTPException(404, ACCOUNT_NOT_FOUND)
    outcome = await sync_account(account, adapter, state.session_factory)
    await _reload_portfolio_state(state)
    return AccountConnectResponse(login_url="", state=outcome.status)


@router.put("/{account_id}/auto-login")
async def save_auto_login_credentials(
    account_id: str, req: BrowserLoginCredentialsRequest
) -> AccountConnectResponse:
    """Save Zerodha/Upstox web-login credentials and verify them with a real login."""
    state = get_state()
    async with state.session_factory() as db:
        account = await db.get(Account, account_id)
    if account is None or account.broker not in BROWSER_LOGIN_BROKERS:
        raise HTTPException(404, ACCOUNT_NOT_FOUND)
    totp_secret = _resolve_totp_secret(req.totp_secret, req.totp_qr_image, account.broker)
    await save_browser_login(
        state, account_id, account.broker, req.user_id, req.password, totp_secret
    )
    status = await browser_auto_login(state, account_id)
    return AccountConnectResponse(login_url="", state=status)


@router.delete("/{account_id}/auto-login", status_code=204)
async def delete_auto_login_credentials(account_id: str) -> None:
    state = get_state()
    async with state.session_factory() as db:
        await db.execute(
            delete(BrokerLoginCredential).where(BrokerLoginCredential.account_id == account_id)
        )
        await db.commit()


@router.post("/{account_id}/request-token")
async def request_upstox_access_token(account_id: str) -> dict[str, str | None]:
    """Ask Upstox to send an approval prompt; the token arrives on the webhook."""
    state = get_state()
    async with state.session_factory() as db:
        account = await db.get(Account, account_id)
    if account is None or account.broker != "upstox":
        raise HTTPException(404, ACCOUNT_NOT_FOUND)
    expiry = await request_upstox_token(state, account_id)
    return {"status": "pending_approval", "approve_before": expiry}


@router.post("/webhook/upstox")
async def upstox_token_webhook(request: Request) -> dict[str, str]:
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(400, "Invalid payload.")
    status = await handle_upstox_webhook(get_state(), payload)
    return {"status": status}


@router.post("/{account_id}/sync")
async def sync_one(account_id: str) -> dict[str, object]:
    state = get_state()
    async with state.session_factory() as db:
        account = await db.get(Account, account_id)
    if account is None:
        raise HTTPException(404, ACCOUNT_NOT_FOUND)
    if not account.enabled:
        raise HTTPException(400, "Enable this account before syncing it.")
    adapter = state.account_adapters.get(account.id) or state.adapters.get(account.broker)
    if adapter is None:
        raise HTTPException(400, f"No adapter for broker {account.broker}.")
    outcome = await sync_account(account, adapter, state.session_factory)
    await _reload_portfolio_state(state)
    if outcome.status == "ok":
        _schedule_angel_live_prices_refresh(state)
    return {"status": outcome.status, "error_code": outcome.error_code}


@router.post("/{account_id}/reconnect")
async def reconnect_account(
    account_id: str, req: AccountReconnectRequest | None = None
) -> AccountConnectResponse:
    state = get_state()
    async with state.session_factory() as db:
        account = await db.get(Account, account_id)
    if account is None:
        raise HTTPException(404, ACCOUNT_NOT_FOUND)
    adapter = state.account_adapters.get(account.id) or state.adapters.get(account.broker)
    if adapter is None:
        raise HTTPException(400, f"No adapter for broker {account.broker}.")
    if account.broker in TOTP_API_BROKERS:
        if req and req.totp_code:
            if not isinstance(adapter, AngelOneBrokerAdapter):
                raise HTTPException(400, "Angel One adapter is unavailable.")
            adapter = adapter.with_totp_code(req.totp_code)
            state.account_adapters[account.id] = adapter
        session = await adapter.exchange_token({})
        async with state.session_factory() as db:
            stored_account = await db.get(Account, account.id)
            if stored_account is None:
                raise HTTPException(404, ACCOUNT_NOT_FOUND)
            store_session(stored_account, session)
            await db.commit()
            account = stored_account
        outcome = await sync_account(account, adapter, state.session_factory)
        await _reload_portfolio_state(state)
        if outcome.status == "ok" and isinstance(adapter, AngelOneBrokerAdapter):
            await _restart_angel_live_prices(state, adapter, session)
        elif outcome.status == "ok":
            _schedule_angel_live_prices_refresh(state)
        return AccountConnectResponse(login_url="", state=outcome.status)
    if account.broker in BROWSER_LOGIN_BROKERS and await has_browser_login(state, account.id):
        status = await browser_auto_login(state, account.id)
        return AccountConnectResponse(login_url="", state=status)
    oauth_state = issue_state(account.broker, adapter=adapter, account_id=account.id)
    return AccountConnectResponse(login_url=adapter.login_url(oauth_state), state=oauth_state)


@router.patch("/{account_id}")
async def patch_account(account_id: str, req: AccountPatchRequest) -> AccountOut:
    state = get_state()
    async with state.session_factory() as db:
        account = await db.get(Account, account_id)
        if account is None:
            raise HTTPException(404, ACCOUNT_NOT_FOUND)
        if req.nickname is not None:
            account.nickname = req.nickname
        if req.enabled is not None and req.enabled != account.enabled:
            account.enabled = req.enabled
            if not req.enabled:
                account.status = "disabled"
            elif account.status == "disabled":
                expires_at = account.token_expires_at
                now = datetime.now(UTC)
                valid = expires_at is not None and expires_at.replace(tzinfo=UTC) > now
                account.status = "connected" if valid else "needs_reconnect"
        account.updated_at = datetime.now(UTC)
        await db.commit()
        out = AccountOut(
            id=account.id,
            broker=account.broker,
            nickname=account.nickname,
            masked_account_id=account.masked_account_id,
            status=account.status,
            last_sync_at=account.last_sync_at,
            enabled=account.enabled,
        )
    if req.enabled is not None:
        await _reload_portfolio_state(state)
        _schedule_angel_live_prices_refresh(state)
    return out


@router.delete("/{account_id}", status_code=204)
async def delete_account(account_id: str) -> None:
    state = get_state()
    async with state.session_factory() as db:
        account = await db.get(Account, account_id)
        if account is None:
            raise HTTPException(404, ACCOUNT_NOT_FOUND)
        await db.execute(delete(SyncRun).where(SyncRun.account_id == account_id))
        await db.execute(delete(HoldingRow).where(HoldingRow.account_id == account_id))
        await db.execute(delete(PositionRow).where(PositionRow.account_id == account_id))
        await db.execute(delete(BrokerCredential).where(BrokerCredential.account_id == account_id))
        await db.execute(
            delete(BrokerLoginCredential).where(BrokerLoginCredential.account_id == account_id)
        )
        await db.delete(account)
        await db.commit()
    state.account_adapters.pop(account_id, None)
    await _reload_portfolio_state(state)
    _schedule_angel_live_prices_refresh(state)


async def _reload_portfolio_state(state: AppState) -> None:
    if state.valuation is not None:
        await state.valuation.load()
    if state.positions is not None:
        await state.positions.load()
