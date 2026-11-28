"""Portfolio WebSocket: initial snapshot, then valuation deltas."""

import asyncio
import contextlib
import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.api.deps import get_state
from app.logging import get_logger

log = get_logger(__name__)
router = APIRouter()


@router.websocket("/ws/portfolio")
async def portfolio_ws(ws: WebSocket) -> None:
    await ws.accept()
    state = get_state()
    queue: asyncio.Queue[dict[str, object]] = asyncio.Queue(maxsize=1000)
    state.ws_clients.add(queue)
    log.info("ws.client_connected", clients=len(state.ws_clients))
    try:
        if state.valuation is not None and state.valuation.summary is not None:
            s = state.valuation.summary
            await ws.send_text(
                json.dumps(
                    {
                        "type": "snapshot",
                        "live_prices_connected": bool(
                            state.market_data and state.market_data.connected
                        ),
                        "summary": {
                            "current_value": str(s.current_value),
                            "invested_value": str(s.invested_value),
                            "unrealized_pnl": str(s.unrealized_pnl),
                            "pnl_percent": str(s.pnl_percent)
                            if s.pnl_percent is not None
                            else None,
                            "day_pnl": str(s.day_pnl) if s.day_pnl is not None else None,
                            "day_pnl_percent": str(s.day_pnl_percent)
                            if s.day_pnl_percent is not None
                            else None,
                            "updated_at": s.updated_at.isoformat(),
                        },
                    }
                )
            )
        while True:
            update = await queue.get()
            await ws.send_text(json.dumps(update))
    except WebSocketDisconnect:
        pass
    finally:
        state.ws_clients.discard(queue)
        log.info("ws.client_disconnected", clients=len(state.ws_clients))


def broadcast(update: dict[str, object]) -> None:
    """Called by the valuation engine's on_update hook."""
    state = get_state()
    for queue in state.ws_clients:
        with contextlib.suppress(asyncio.QueueFull):
            queue.put_nowait(update)
