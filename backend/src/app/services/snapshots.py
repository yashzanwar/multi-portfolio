"""Daily portfolio snapshots — the only truthful source of history.

A snapshot is written at end of day (18:00 IST); the performance chart fills
up over time from these rows alone.
"""

from datetime import UTC, datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import PortfolioSnapshot
from app.logging import get_logger
from app.services.valuation import ValuationEngine

log = get_logger(__name__)


async def write_daily_snapshot(
    session_factory: async_sessionmaker[AsyncSession], valuation: ValuationEngine
) -> None:
    """Idempotent: one row per calendar day (IST)."""
    if valuation.summary is None:
        log.warning("snapshot.skipped_no_summary")
        return
    ist_now = datetime.now(UTC) + timedelta(hours=5, minutes=30)
    today = ist_now.date()
    s = valuation.summary
    async with session_factory() as db:
        existing = (
            await db.execute(
                select(PortfolioSnapshot).where(PortfolioSnapshot.captured_on == today)
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.invested_value = s.invested_value
            existing.current_value = s.current_value
            existing.unrealized_pnl = s.unrealized_pnl
            existing.day_pnl = s.day_pnl
        else:
            db.add(
                PortfolioSnapshot(
                    captured_on=today,
                    invested_value=s.invested_value,
                    current_value=s.current_value,
                    unrealized_pnl=s.unrealized_pnl,
                    day_pnl=s.day_pnl,
                )
            )
        await db.commit()
    log.info("snapshot.written", date=today.isoformat())


def start_scheduler(
    session_factory: async_sessionmaker[AsyncSession], valuation: ValuationEngine
) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone="Asia/Kolkata")
    # EOD snapshot at 18:00 IST, Monday-Friday.
    scheduler.add_job(
        write_daily_snapshot,
        "cron",
        day_of_week="mon-fri",
        hour=18,
        minute=0,
        args=[session_factory, valuation],
        id="daily_snapshot",
        replace_existing=True,
    )
    scheduler.start()
    log.info("scheduler.started")
    return scheduler
