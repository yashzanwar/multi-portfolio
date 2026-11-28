"""Mutual fund refresh: request CAS -> wait for the CAMS email -> import -> NAVs."""

import asyncio
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.api.deps import AppState
from app.brokers.errors import BrokerConfigurationError, BrokerError
from app.db.models import AlgoSetting, IntegrationCredential, MfSyncRun
from app.logging import get_logger
from app.mf.cas_import import import_pdf
from app.mf.cas_request import request_cas
from app.mf.nav import update_navs
from app.security.secrets import decrypt
from app.services.integrations import gmail_reader

log = get_logger(__name__)

CAMS = "cams"
CAMS_SENDER_HINT = "camsonline.com"
CAS_SUBJECT_HINT = "Consolidated Account Statement"
EMAIL_WAIT = timedelta(minutes=30)
EMAIL_POLL_S = 30
IST = ZoneInfo("Asia/Kolkata")
DAILY_AFTER = time(7, 30)
RETRY_FAILED_AFTER = timedelta(hours=3)
MAX_DAILY_ATTEMPTS = 2
FULL_HISTORY_FROM = date(2000, 1, 1)
# Generic key/value row marking that a since-inception CAS has been imported.
FULL_HISTORY_KEY = "mf_full_history_at"

_tasks: set[asyncio.Task[None]] = set()
_running = False


def is_running() -> bool:
    return _running


async def cams_settings(state: AppState) -> tuple[str, str] | None:
    async with state.session_factory() as db:
        row = await db.get(IntegrationCredential, CAMS)
    if row is None:
        return None
    return decrypt(row.username_encrypted), decrypt(row.secret_encrypted)


def start_refresh(state: AppState, trigger: str, full_history: bool = False) -> bool:
    global _running
    if _running:
        return False
    _running = True
    task = asyncio.create_task(_refresh(state, trigger, full_history))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return True


async def _set(state: AppState, run_id: str, **values: object) -> None:
    async with state.session_factory() as db:
        run = await db.get(MfSyncRun, run_id)
        if run is None:
            return
        for key, value in values.items():
            setattr(run, key, value)
        await db.commit()


async def _refresh(state: AppState, trigger: str, full_history: bool) -> None:
    global _running
    started = datetime.now(UTC)
    async with state.session_factory() as db:
        run = MfSyncRun(trigger=trigger, status="running", step="requesting")
        db.add(run)
        await db.commit()
        run_id = run.id
    try:
        settings = await cams_settings(state)
        reader = await gmail_reader(state)
        if settings is None:
            raise BrokerConfigurationError("Add your CAS email and PDF password first.")
        if reader is None:
            raise BrokerConfigurationError("Connect Gmail in Settings to receive the CAS.")
        email, password = settings

        full = full_history or not await has_full_history(state)
        reference = await request_cas(email, password, FULL_HISTORY_FROM if full else None)
        await _set(state, run_id, step="waiting_for_email", reference=reference)

        deadline = started + EMAIL_WAIT
        found = None
        while datetime.now(UTC) < deadline:
            await asyncio.sleep(EMAIL_POLL_S)
            found = await reader.latest_pdf(CAMS_SENDER_HINT, started, CAS_SUBJECT_HINT)
            if found:
                break
        if found is None:
            raise BrokerError("The CAS email did not arrive within 30 minutes.", broker=CAMS)

        await _set(state, run_id, step="importing")
        async with state.session_factory() as db:
            schemes = await import_pdf(db, found[1], password)
            if full:
                stamp = datetime.now(UTC).isoformat()
                await db.merge(AlgoSetting(key=FULL_HISTORY_KEY, value=stamp))
                await db.commit()
        await _refresh_navs(state)
        await _set(state, run_id, status="ok", step="done", schemes=schemes,
                   finished_at=datetime.now(UTC))
    except Exception as exc:
        message = getattr(exc, "message", None) or "MF refresh failed."
        log.warning("mf_refresh.failed", detail=str(exc)[:300])
        await _set(state, run_id, status="error", error=message, finished_at=datetime.now(UTC))
    finally:
        _running = False


async def has_full_history(state: AppState) -> bool:
    async with state.session_factory() as db:
        return await db.get(AlgoSetting, FULL_HISTORY_KEY) is not None


async def import_upload(state: AppState, pdf: bytes, password: str | None) -> int:
    """Import a CAS PDF uploaded by hand (uses the stored password if none given)."""
    if not password:
        settings = await cams_settings(state)
        if settings is None:
            raise BrokerConfigurationError("Enter the PDF password.")
        password = settings[1]
    async with state.session_factory() as db:
        run = MfSyncRun(trigger="upload", status="running", step="importing")
        db.add(run)
        await db.commit()
        run_id = run.id
    try:
        async with state.session_factory() as db:
            schemes = await import_pdf(db, pdf, password)
    except Exception as exc:
        await _set(state, run_id, status="error", error=getattr(exc, "message", str(exc)),
                   finished_at=datetime.now(UTC))
        raise
    await _refresh_navs(state)
    await _set(state, run_id, status="ok", step="done", schemes=schemes,
               finished_at=datetime.now(UTC))
    return schemes


async def _refresh_navs(state: AppState) -> None:
    try:
        async with state.session_factory() as db:
            await update_navs(db)
    except BrokerError as exc:
        log.warning("mf_nav.failed", detail=exc.detail or exc.message)


async def nav_job(state: AppState) -> None:
    await _refresh_navs(state)


async def daily_cas(state: AppState) -> None:
    """Scheduled every few minutes: one CAS refresh per day after 07:30 IST."""
    if _running:
        return
    now = datetime.now(UTC)
    local = now.astimezone(IST)
    if local.time() < DAILY_AFTER or await cams_settings(state) is None:
        return
    day_start = datetime.combine(local.date(), DAILY_AFTER, IST).astimezone(UTC)
    async with state.session_factory() as db:
        runs = (
            await db.execute(
                select(MfSyncRun)
                .where(MfSyncRun.started_at >= day_start, MfSyncRun.trigger != "upload")
                .order_by(MfSyncRun.started_at.desc())
            )
        ).scalars().all()
    if any(r.status in ("ok", "running") for r in runs):
        return
    if len(runs) >= MAX_DAILY_ATTEMPTS:
        return
    if runs and now - _aware(runs[0].started_at) < RETRY_FAILED_AFTER:
        return
    start_refresh(state, "scheduled")


async def mark_interrupted_runs(state: AppState) -> None:
    """Runs left 'running' by a restart can never finish; mark them failed."""
    async with state.session_factory() as db:
        for run in (
            await db.execute(select(MfSyncRun).where(MfSyncRun.status == "running"))
        ).scalars():
            run.status = "error"
            run.error = "Interrupted by an app restart."
            run.finished_at = datetime.now(UTC)
        await db.commit()


async def latest_run(state: AppState) -> MfSyncRun | None:
    async with state.session_factory() as db:
        return (
            await db.execute(select(MfSyncRun).order_by(MfSyncRun.started_at.desc()).limit(1))
        ).scalar_one_or_none()


async def last_success(state: AppState) -> datetime | None:
    async with state.session_factory() as db:
        value = (
            await db.execute(
                select(func.max(MfSyncRun.finished_at)).where(MfSyncRun.status == "ok")
            )
        ).scalar_one_or_none()
    return value


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)
