"""Two-leg execution with leg-risk protection.

Entry: SELL futures first (harder to fill), then BUY the same filled quantity
of stock. If the stock leg cannot be filled after re-pricing, the unmatched
futures are bought back so we never sit with a naked short.
Exit: BUY futures back first, then SELL the stock.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from app.algo.broker import ExecutionBroker, OrderRequest, OrderStatus
from app.algo.config import AlgoConfig
from app.algo.costs import Side
from app.algo.models import ArbPair, Quote

HUNDRED = Decimal("100")
POLL_SECONDS = 0.25


@dataclass(frozen=True)
class OrderRecord:
    purpose: str  # entry / exit / unwind
    leg: str  # spot / fut
    request: OrderRequest
    order_id: str
    status: OrderStatus


@dataclass
class LegResult:
    filled_qty: int = 0
    notional: Decimal = Decimal("0")
    orders: list[OrderRecord] = field(default_factory=list)

    @property
    def avg_price(self) -> Decimal:
        return self.notional / self.filled_qty if self.filled_qty else Decimal("0")


@dataclass
class PairResult:
    status: str  # open / skipped / unwound / closed / exit_incomplete
    qty: int
    spot: LegResult
    fut: LegResult
    unwind: LegResult | None = None
    message: str = ""

    @property
    def orders(self) -> list[OrderRecord]:
        out = [*self.fut.orders, *self.spot.orders]
        if self.unwind:
            out.extend(self.unwind.orders)
        return out


def round_to_tick(price: Decimal, tick: Decimal, side: Side) -> Decimal:
    steps = (price / tick).to_integral_value(
        rounding=ROUND_CEILING if side is Side.BUY else ROUND_FLOOR
    )
    return (steps * tick).quantize(tick)


class PairExecutor:
    def __init__(
        self,
        broker: ExecutionBroker,
        quote_for: Callable[[str], Quote | None],
        cfg: AlgoConfig,
        *,
        poll_seconds: float = POLL_SECONDS,
    ) -> None:
        self._broker = broker
        self._quote_for = quote_for
        self._cfg = cfg
        self._poll = poll_seconds

    async def enter(self, pair: ArbPair, qty: int) -> PairResult:
        cfg = self._cfg
        fut = await self._leg(
            pair, "fut", "entry", Side.SELL, qty, cfg.fut_leg_timeout_sec, attempts=1
        )
        if fut.filled_qty == 0:
            return PairResult("skipped", 0, LegResult(), fut, message="Futures leg not filled")
        spot = await self._leg(
            pair,
            "spot",
            "entry",
            Side.BUY,
            fut.filled_qty,
            cfg.spot_leg_timeout_sec,
            attempts=cfg.max_reprice_attempts,
        )
        excess = fut.filled_qty - spot.filled_qty
        if excess == 0:
            return PairResult("open", spot.filled_qty, spot, fut)
        unwind = await self._leg(
            pair,
            "fut",
            "unwind",
            Side.BUY,
            excess,
            cfg.fut_leg_timeout_sec,
            attempts=cfg.max_reprice_attempts,
        )
        if spot.filled_qty == 0:
            return PairResult(
                "unwound", 0, spot, fut, unwind, message="Stock leg not filled; futures unwound"
            )
        return PairResult(
            "open", spot.filled_qty, spot, fut, unwind, message="Partial fill; excess unwound"
        )

    async def exit(self, pair: ArbPair, qty: int) -> PairResult:
        cfg = self._cfg
        fut = await self._leg(
            pair,
            "fut",
            "exit",
            Side.BUY,
            qty,
            cfg.fut_leg_timeout_sec,
            attempts=cfg.max_reprice_attempts,
        )
        spot = await self._leg(
            pair,
            "spot",
            "exit",
            Side.SELL,
            qty,
            cfg.spot_leg_timeout_sec,
            attempts=cfg.max_reprice_attempts,
        )
        if fut.filled_qty == qty and spot.filled_qty == qty:
            return PairResult("closed", qty, spot, fut)
        return PairResult(
            "exit_incomplete",
            qty,
            spot,
            fut,
            message=f"Exit filled fut {fut.filled_qty}/{qty}, stock {spot.filled_qty}/{qty}",
        )

    async def _leg(
        self,
        pair: ArbPair,
        leg: str,
        purpose: str,
        side: Side,
        qty: int,
        wait_seconds: float,
        *,
        attempts: int,
    ) -> LegResult:
        result = LegResult()
        token = pair.fut_token if leg == "fut" else pair.spot_token
        for attempt in range(max(attempts, 1)):
            remaining = qty - result.filled_qty
            if remaining <= 0:
                break
            quote = self._quote_for(token)
            if quote is None or quote.bid <= 0 or quote.ask <= 0:
                break
            req = OrderRequest(
                exchange="NFO" if leg == "fut" else "NSE",
                tradingsymbol=pair.fut_symbol if leg == "fut" else pair.spot_symbol,
                token=token,
                side=side,
                qty=remaining,
                price=self._limit_price(quote, side, remaining, attempt, pair.tick_size),
                product="CARRYFORWARD" if leg == "fut" else "DELIVERY",
            )
            order_id = await self._broker.place(req)
            status = await self._wait(order_id, wait_seconds)
            if status.state == "open":
                await self._broker.cancel(order_id)
                status = await self._broker.status(order_id)
            result.filled_qty += status.filled_qty
            result.notional += status.avg_price * status.filled_qty
            result.orders.append(OrderRecord(purpose, leg, req, order_id, status))
        return result

    def _limit_price(
        self, quote: Quote, side: Side, qty: int, attempt: int, tick: Decimal
    ) -> Decimal:
        """Limit at the deepest visible level needed for the full quantity,
        so one order can sweep the book; widened on each re-price."""
        step = self._cfg.reprice_step_pct / HUNDRED * attempt
        if side is Side.BUY:
            base = quote.worst_price(quote.asks, qty) if quote.asks else None
            return round_to_tick((base or quote.ask) * (1 + step), tick, side)
        base = quote.worst_price(quote.bids, qty) if quote.bids else None
        return round_to_tick((base or quote.bid) * (1 - step), tick, side)

    async def _wait(self, order_id: str, wait_seconds: float) -> OrderStatus:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait_seconds
        while True:
            status = await self._broker.status(order_id)
            if status.state != "open" or loop.time() >= deadline:
                return status
            await asyncio.sleep(self._poll)
