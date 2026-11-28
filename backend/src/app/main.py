"""FastAPI application entrypoint. Local-first: binds to 127.0.0.1 only."""

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import API_VERSION, __version__
from app.algo.engine import AlgoEngine
from app.api.deps import AppState, init_state
from app.api.routes import accounts, algo, dashboard, integrations, mutual_funds, realised
from app.api.schemas import HealthOut
from app.api.websocket import broadcast
from app.api.websocket import router as ws_router
from app.brokers.angel_one import AngelOneBrokerAdapter
from app.brokers.base import BrokerAdapter, BrokerSession
from app.brokers.errors import AuthenticationExpiredError, BrokerError
from app.brokers.groww import GrowwAdapter
from app.brokers.kite import KiteAdapter
from app.brokers.upstox import UpstoxAdapter
from app.config import broker_callback_url, get_settings
from app.database import Base
from app.db.models import Account, BrokerCredential
from app.logging import configure_logging, get_logger
from app.security.secrets import decrypt
from app.services.account_service import can_feed_prices, decrypt_session
from app.services.live_prices import start_angel_live_prices, stop_live_prices
from app.services.positions import PositionBook
from app.services.valuation import ValuationEngine
from app.spa import SPAStaticFiles

log = get_logger(__name__)
UPSTOX_WEBHOOK_PATH = "/api/accounts/webhook/upstox"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging()

    engine = create_async_engine(settings.database_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    adapters: dict[str, BrokerAdapter] = {}
    account_adapters: dict[str, BrokerAdapter] = {}
    angel_live: tuple[AngelOneBrokerAdapter, BrokerSession] | None = None
    if settings.kite_api_key:
        adapters["kite"] = KiteAdapter(settings.kite_api_key, settings.kite_api_secret)
    async with session_factory() as db:
        credentials = (await db.execute(select(BrokerCredential))).scalars()
        for credential in credentials:
            api_key = decrypt(credential.api_key_encrypted)
            secret = decrypt(credential.api_secret_encrypted)
            if credential.broker == "kite":
                account_adapters[credential.account_id] = KiteAdapter(api_key, secret)
            elif credential.broker == "upstox":
                account_adapters[credential.account_id] = UpstoxAdapter(
                    api_key, secret, broker_callback_url(settings, "upstox")
                )
            elif credential.broker == "groww":
                account_adapters[credential.account_id] = GrowwAdapter(api_key, secret)
            elif credential.broker == "angel_one":
                angel = json.loads(secret)
                adapter = AngelOneBrokerAdapter(
                    api_key=api_key,
                    client_code=angel["client_code"],
                    pin=angel["pin"],
                    totp_secret=angel.get("totp_secret") or None,
                    proxy_url=settings.angel_proxy_url or None,
                )
                account_adapters[credential.account_id] = adapter
                account = await db.get(Account, credential.account_id)
                if account and can_feed_prices(account):
                    try:
                        session = decrypt_session(account)
                    except AuthenticationExpiredError:
                        pass
                    else:
                        if session.feed_token:
                            angel_live = (adapter, session)
    if settings.angel_api_key:
        async with session_factory() as db:
            angel_acct = (
                await db.execute(select(Account).where(Account.broker == "angel_one"))
            ).scalar_one_or_none()
        totp_secret = ""
        if angel_acct and angel_acct.totp_secret_encrypted:
            totp_secret = decrypt(angel_acct.totp_secret_encrypted)
        if totp_secret:
            adapters["angel_one"] = AngelOneBrokerAdapter(
                api_key=settings.angel_api_key,
                client_code=settings.angel_client_code,
                pin=settings.angel_pin,
                totp_secret=totp_secret,
                proxy_url=settings.angel_proxy_url or None,
            )
    if settings.upstox_client_id:
        adapters["upstox"] = UpstoxAdapter(
            settings.upstox_client_id,
            settings.upstox_client_secret,
            broker_callback_url(settings, "upstox"),
        )

    valuation = ValuationEngine(session_factory, on_update=broadcast)
    await valuation.load()
    positions = PositionBook(session_factory)
    await positions.load()

    from app.services.snapshots import start_scheduler

    scheduler = start_scheduler(session_factory, valuation)

    state = AppState(
        session_factory=session_factory,
        adapters=adapters,
        account_adapters=account_adapters,
        valuation=valuation,
        positions=positions,
    )
    init_state(state)
    from app.services.auto_login import ensure_sessions

    # Re-login expired sessions at startup and every few minutes (catches up after the
    # Mac was off or asleep). next_run_time=now -> first check right after startup.
    scheduler.add_job(
        ensure_sessions,
        "interval",
        minutes=settings.auto_login_check_minutes,
        next_run_time=datetime.now(UTC) + timedelta(seconds=5),
        args=[state],
        id="ensure_sessions",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=None,
    )
    from app.services.realised import daily_refresh

    # Realised P&L: once per weekday after 07:00 IST, catching up if the Mac was off.
    scheduler.add_job(
        daily_refresh,
        "interval",
        minutes=15,
        next_run_time=datetime.now(UTC) + timedelta(minutes=2),
        args=[state],
        id="realised_daily_refresh",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=None,
    )
    from app.services import mutual_funds as mf

    await mf.mark_interrupted_runs(state)
    # Mutual funds: one CAS request per day after 07:30 IST (opens Chrome briefly),
    # and AMFI NAVs hourly (published nightly; cheap to re-check).
    scheduler.add_job(
        mf.daily_cas,
        "interval",
        minutes=15,
        next_run_time=datetime.now(UTC) + timedelta(minutes=3),
        args=[state],
        id="mf_daily_cas",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=None,
    )
    scheduler.add_job(
        mf.nav_job,
        "interval",
        hours=1,
        next_run_time=datetime.now(UTC) + timedelta(seconds=30),
        args=[state],
        id="mf_nav",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=None,
    )
    state.algo = AlgoEngine(
        session_factory,
        account_adapters,
        broadcast,
        proxy_url=settings.angel_proxy_url or None,
        shared_feed=lambda: state.market_data,
    )
    await state.algo.start()
    if angel_live:
        adapter, session = angel_live
        state.market_data, state.market_data_task = await start_angel_live_prices(
            session_factory,
            valuation,
            positions,
            adapter,
            session,
            on_status=lambda connected: broadcast(
                {"type": "market_data_status", "connected": connected}
            ),
            on_update=broadcast,
        )
    log.info("app.started", adapters=list(adapters))
    yield
    if state.market_data_refresh_task:
        state.market_data_refresh_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await state.market_data_refresh_task
    await stop_live_prices(state.market_data, state.market_data_task)
    await state.algo.stop()
    scheduler.shutdown(wait=False)
    await engine.dispose()


app = FastAPI(title="Portfolio Dashboard", lifespan=lifespan)


@app.exception_handler(BrokerError)
async def broker_error_handler(request: Request, exc: BrokerError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.http_status,
        content={"code": exc.code, "message": exc.message},
    )


@app.middleware("http")
async def host_guard(
    request: Request, call_next: Callable[[Request], Coroutine[Any, Any, Response]]
) -> Response:
    """Localhost-only: reject DNS-rebinding via unexpected Host headers.

    The Upstox token webhook arrives via a public tunnel; it is safe to expose
    because a pushed token is only stored after Upstox itself accepts it."""
    host = (request.headers.get("host") or "").split(":")[0]
    is_webhook = request.method == "POST" and request.url.path == UPSTOX_WEBHOOK_PATH
    if host not in ("127.0.0.1", "localhost", "[::1]") and not is_webhook:
        return JSONResponse(
            status_code=403, content={"code": "FORBIDDEN", "message": "Local only."}
        )
    response: Response = await call_next(request)
    return response


settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["*"],
)

app.include_router(dashboard.router)
app.include_router(accounts.router)
app.include_router(algo.router)
app.include_router(realised.router)
app.include_router(integrations.router)
app.include_router(mutual_funds.router)
app.include_router(ws_router)


@app.get("/api/health")
async def health() -> HealthOut:
    return HealthOut(
        status="ok",
        ready=True,
        version=__version__,
        api_version=API_VERSION,
        timestamp=datetime.now(UTC),
    )


if settings.frontend_dist_path.is_dir():
    app.mount("/", SPAStaticFiles(settings.frontend_dist_path), name="frontend")
