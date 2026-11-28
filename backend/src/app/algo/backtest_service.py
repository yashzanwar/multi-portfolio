"""Runs backtests in the background and stores results."""

import asyncio
import json
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.algo import bhavcopy
from app.algo.backtest import BacktestResult, recording_frames, run_backtest
from app.algo.config import AlgoConfig
from app.algo.market_events import MarketFlags, ban_list, corporate_actions
from app.algo.recorder import available_recording_days, recording_path
from app.db.models import AlgoBacktestRun
from app.logging import get_logger

log = get_logger(__name__)

Source = Literal["bhavcopy", "recordings"]
_tasks: set[asyncio.Task[None]] = set()


async def start_backtest(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    source: Source,
    start: date,
    end: date,
    cfg: AlgoConfig,
    half_spread_pct: Decimal,
) -> str:
    params = {"config": cfg.model_dump(mode="json"), "half_spread_pct": str(half_spread_pct)}
    async with session_factory() as db:
        run = AlgoBacktestRun(source=source, start=start, end=end, params=json.dumps(params))
        db.add(run)
        await db.commit()
        run_id = run.id
    task = asyncio.create_task(
        _execute(session_factory, run_id, source, start, end, cfg, half_spread_pct)
    )
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return run_id


async def _execute(
    session_factory: async_sessionmaker[AsyncSession],
    run_id: str,
    source: Source,
    start: date,
    end: date,
    cfg: AlgoConfig,
    half_spread_pct: Decimal,
) -> None:
    try:
        result = await _run(source, start, end, cfg, half_spread_pct)
        payload = json.dumps(
            {
                "summary": result.summary,
                "equity_curve": result.equity_curve,
                "monthly_returns": result.monthly_returns,
                "trades": [asdict(t) for t in result.trades],
            }
        )
        status, error = "done", None
    except Exception as exc:
        log.exception("algo.backtest_failed", run_id=run_id)
        payload, status, error = None, "failed", str(exc)[:500]
    async with session_factory() as db:
        run = await db.get(AlgoBacktestRun, run_id)
        if run is not None:
            run.status = status
            run.result = payload
            run.error = error
            run.finished_at = datetime.now(UTC)
            await db.commit()


async def _market_flags(cfg: AlgoConfig, days: list[date]) -> Callable[[date], MarketFlags]:
    """Historical ban lists and corporate actions for every backtest day."""
    if not days:
        return lambda _day: MarketFlags()
    bans: dict[date, frozenset[str]] = {}
    if cfg.skip_fno_ban:
        for day in days:
            # A missing archive file is treated as "no bans" for that day.
            bans[day] = await ban_list(day) or frozenset()
    actions = (
        await corporate_actions(days[0], days[-1] + timedelta(days=70))
        if cfg.skip_corporate_actions
        else {}
    )
    return lambda day: MarketFlags(banned=bans.get(day, frozenset()), actions=actions)


async def _run(
    source: Source, start: date, end: date, cfg: AlgoConfig, half_spread_pct: Decimal
) -> BacktestResult:
    if source == "recordings":
        days = [d for d in available_recording_days() if start <= d <= end]
        if not days:
            raise ValueError("No recorded data in this range yet. The recorder runs live.")
        return await run_backtest(
            recording_frames(recording_path(d) for d in days),
            cfg,
            intraday=True,
            flags_for=await _market_flags(cfg, days),
        )
    days = await bhavcopy.download_range(start, end)
    if not days:
        raise ValueError("No NSE bhavcopy data found for this range (available from Jul 2024).")
    frames = await asyncio.to_thread(lambda: list(bhavcopy.frames(days, half_spread_pct)))
    # The synthetic spread is a cost assumption, not a liquidity signal.
    cfg = cfg.model_copy(
        update={"max_spread_pct": max(cfg.max_spread_pct, half_spread_pct * 2 + Decimal("0.01"))}
    )
    return await run_backtest(
        frames, cfg, intraday=False, flags_for=await _market_flags(cfg, days)
    )
