"""Algo trading routes: status, settings, scanner, trades, what-ifs, backtests."""

import json
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.algo.backtest_service import start_backtest
from app.algo.config import AlgoConfig
from app.algo.engine import AlgoEngine
from app.algo.recorder import available_recording_days
from app.api.deps import get_state
from app.db.models import AlgoBacktestRun, AlgoEvent, AlgoOrder, AlgoTrade, AlgoWhatIf

router = APIRouter(prefix="/api/algo", tags=["algo"])


def _engine() -> AlgoEngine:
    engine = get_state().algo
    if engine is None:
        raise HTTPException(503, "Algo engine not running.")
    return engine


def _row(obj: object, fields: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in fields:
        value = getattr(obj, name)
        out[name] = (
            str(value)
            if isinstance(value, Decimal)
            else value.isoformat()
            if hasattr(value, "isoformat")
            else value
        )
    return out


TRADE_FIELDS = [
    "id", "mode", "status", "symbol", "expiry", "lot_size", "qty", "spot_symbol", "fut_symbol",
    "spot_entry", "fut_entry", "spot_exit", "fut_exit", "capital_required",
    "expected_annual_pct", "expected_net_pnl", "costs", "realized_pnl", "exit_reason",
    "message", "opened_at", "closed_at",
]  # fmt: skip
ORDER_FIELDS = [
    "id", "purpose", "leg", "broker_order_id", "tradingsymbol", "side", "qty", "limit_price",
    "status", "filled_qty", "avg_price", "message", "created_at",
]  # fmt: skip
WHAT_IF_FIELDS = [
    "id", "symbol", "expiry", "qty", "spot_entry", "fut_entry", "capital_required",
    "expected_annual_pct", "status", "current_pnl", "current_annual_pct", "exit_reason",
    "traded", "opened_at", "closed_at",
]  # fmt: skip


@router.get("/status")
async def status() -> dict[str, Any]:
    return _engine().status()


@router.get("/config")
async def get_config() -> AlgoConfig:
    return _engine().cfg


@router.put("/config")
async def put_config(cfg: AlgoConfig, confirm_live: bool = False) -> AlgoConfig:
    engine = _engine()
    if cfg.mode == "live" and engine.cfg.mode != "live" and not confirm_live:
        raise HTTPException(400, "Switching to live trading needs confirm_live=true.")
    if cfg.mode != engine.cfg.mode:
        async with engine.db() as db:
            open_count = len(
                (
                    await db.execute(
                        select(AlgoTrade.id).where(
                            AlgoTrade.mode == engine.cfg.mode,
                            AlgoTrade.status.in_(("open", "exit_incomplete")),
                        )
                    )
                ).all()
            )
        if open_count:
            raise HTTPException(400, "Close all open trades before switching paper/live.")
    await engine.save_config(cfg)
    return engine.cfg


@router.post("/kill")
async def kill() -> dict[str, Any]:
    engine = _engine()
    await engine.save_config(engine.cfg.model_copy(update={"kill_switch": True, "enabled": False}))
    await engine.event("error", "KILL SWITCH activated: closing all open trades.")
    return engine.status()


@router.post("/resume")
async def resume() -> dict[str, Any]:
    engine = _engine()
    await engine.save_config(engine.cfg.model_copy(update={"kill_switch": False}))
    return engine.status()


@router.post("/feed/reconnect")
async def reconnect_feed() -> dict[str, Any]:
    engine = _engine()
    engine.request_feed_retry()
    return engine.status()


@router.get("/scanner")
async def scanner() -> dict[str, Any]:
    return _engine().scanner_payload()


@router.get("/trades")
async def trades(
    mode: Literal["paper", "live"] | None = None,
    status: Literal["open", "closed"] | None = None,
    limit: int = Query(200, le=1000),
) -> list[dict[str, Any]]:
    engine = _engine()
    stmt = select(AlgoTrade).order_by(AlgoTrade.opened_at.desc()).limit(limit)
    stmt = stmt.where(AlgoTrade.mode == (mode or engine.cfg.mode))
    if status == "open":
        stmt = stmt.where(AlgoTrade.status.in_(("open", "exit_incomplete")))
    elif status == "closed":
        stmt = stmt.where(AlgoTrade.status.not_in(("open", "exit_incomplete")))
    async with engine.db() as db:
        rows = (await db.execute(stmt)).scalars().all()
    out = []
    for t in rows:
        item = _row(t, TRADE_FIELDS)
        spot, fut = engine.quote_for(t.spot_token), engine.quote_for(t.fut_token)
        if t.status in ("open", "exit_incomplete") and spot and fut:
            item["current_basis"] = str(round(fut.ask - spot.bid, 2))
            item["unrealized_pnl"] = str(
                round((spot.bid - t.spot_entry) * t.qty + (t.fut_entry - fut.ask) * t.qty, 2)
            )
        out.append(item)
    return out


@router.get("/execution-stats")
async def execution_stats(mode: Literal["paper", "live"] | None = None) -> dict[str, Any]:
    """How often entries fail on the second leg: decides whether a
    'gap must persist' delay is worth adding."""
    engine = _engine()
    async with engine.db() as db:
        trades = (
            await db.execute(
                select(AlgoTrade).where(AlgoTrade.mode == (mode or engine.cfg.mode))
            )
        ).scalars().all()
    attempts = len(trades)
    skipped = [t for t in trades if t.status == "skipped"]
    unwound = [t for t in trades if t.status == "unwound"]
    partial = [t for t in trades if t.message and t.message.startswith("Partial")]
    unwind_pnl = sum((t.realized_pnl or Decimal("0") for t in unwound), Decimal("0"))
    filled = attempts - len(skipped)
    return {
        "attempts": attempts,
        "opened": attempts - len(skipped) - len(unwound),
        "skipped_fut_not_filled": len(skipped),
        "unwound": len(unwound),
        "partial_fills": len(partial),
        "unwind_rate_pct": round(len(unwound) / filled * 100, 1) if filled else None,
        "unwind_pnl": str(unwind_pnl),
    }


@router.get("/trades/{trade_id}/orders")
async def trade_orders(trade_id: str) -> list[dict[str, Any]]:
    async with _engine().db() as db:
        rows = (
            await db.execute(
                select(AlgoOrder)
                .where(AlgoOrder.trade_id == trade_id)
                .order_by(AlgoOrder.created_at)
            )
        ).scalars().all()
    return [_row(o, ORDER_FIELDS) for o in rows]


@router.post("/trades/{trade_id}/close")
async def close_trade(trade_id: str) -> dict[str, str]:
    await _engine().close_trade(trade_id)
    return {"status": "submitted"}


@router.get("/what-ifs")
async def what_ifs(
    status: Literal["open", "closed"] | None = None, limit: int = Query(300, le=2000)
) -> list[dict[str, Any]]:
    stmt = select(AlgoWhatIf).order_by(AlgoWhatIf.opened_at.desc()).limit(limit)
    if status:
        stmt = stmt.where(AlgoWhatIf.status == status)
    async with _engine().db() as db:
        rows = (await db.execute(stmt)).scalars().all()
    return [_row(w, WHAT_IF_FIELDS) for w in rows]


@router.get("/events")
async def events(limit: int = Query(100, le=1000)) -> list[dict[str, Any]]:
    async with _engine().db() as db:
        rows = (
            await db.execute(select(AlgoEvent).order_by(AlgoEvent.created_at.desc()).limit(limit))
        ).scalars().all()
    return [_row(e, ["id", "level", "message", "created_at"]) for e in rows]


class BacktestIn(BaseModel):
    source: Literal["bhavcopy", "recordings"] = "bhavcopy"
    start: date
    end: date
    half_spread_pct: Decimal = Field(default=Decimal("0.05"), ge=0)
    overrides: dict[str, Any] = Field(default_factory=dict)


@router.post("/backtests")
async def create_backtest(body: BacktestIn) -> dict[str, str]:
    engine = _engine()
    if body.end < body.start:
        raise HTTPException(400, "End date is before start date.")
    cfg = AlgoConfig.model_validate({**engine.cfg.model_dump(), **body.overrides})
    run_id = await start_backtest(
        engine.db,
        source=body.source,
        start=body.start,
        end=body.end,
        cfg=cfg,
        half_spread_pct=body.half_spread_pct,
    )
    return {"id": run_id}


@router.get("/backtests")
async def list_backtests() -> list[dict[str, Any]]:
    async with _engine().db() as db:
        rows = (
            await db.execute(
                select(AlgoBacktestRun).order_by(AlgoBacktestRun.created_at.desc()).limit(50)
            )
        ).scalars().all()
    out = []
    for r in rows:
        item = _row(r, ["id", "source", "start", "end", "status", "error", "created_at"])
        item["summary"] = json.loads(r.result)["summary"] if r.result else None
        out.append(item)
    return out


@router.get("/backtests/{run_id}")
async def get_backtest(run_id: str) -> dict[str, Any]:
    async with _engine().db() as db:
        run = await db.get(AlgoBacktestRun, run_id)
    if run is None:
        raise HTTPException(404, "Backtest not found.")
    item = _row(run, ["id", "source", "start", "end", "status", "error", "created_at"])
    item["params"] = json.loads(run.params)
    item["result"] = json.loads(run.result) if run.result else None
    return item


@router.get("/recordings")
async def recordings() -> list[str]:
    return [d.isoformat() for d in available_recording_days()]
