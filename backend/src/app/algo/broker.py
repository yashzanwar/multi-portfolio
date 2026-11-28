"""Order routing. Paper and live share this interface so the executor,
strategy and risk code are identical in both modes."""

import itertools
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal, Protocol

import httpx

from app.algo.costs import Side
from app.algo.models import Quote
from app.brokers.angel_one import AngelOneBrokerAdapter
from app.brokers.base import BrokerSession
from app.logging import get_logger

log = get_logger(__name__)

OrderState = Literal["open", "complete", "rejected", "cancelled"]


@dataclass(frozen=True)
class OrderRequest:
    exchange: str  # NSE or NFO
    tradingsymbol: str
    token: str
    side: Side
    qty: int
    price: Decimal
    product: str  # DELIVERY or CARRYFORWARD


@dataclass
class OrderStatus:
    state: OrderState
    filled_qty: int = 0
    avg_price: Decimal = Decimal("0")
    message: str = ""


class ExecutionBroker(Protocol):
    name: str

    async def place(self, order: OrderRequest) -> str: ...

    async def status(self, order_id: str) -> OrderStatus: ...

    async def cancel(self, order_id: str) -> None: ...

    async def available_cash(self) -> Decimal | None: ...


@dataclass
class _PaperOrder:
    request: OrderRequest
    status: OrderStatus = field(default_factory=lambda: OrderStatus("open"))
    notional: Decimal = Decimal("0")


class PaperBroker:
    """Fills limit orders against live (or replayed) bid/ask and top-5 depth."""

    name = "paper"

    def __init__(self, quote_for: Callable[[str], Quote | None], *, check_depth: bool = True):
        self._quote_for = quote_for
        self._check_depth = check_depth
        self._orders: dict[str, _PaperOrder] = {}
        # Depth used per token on the current quote; resets when a new quote arrives.
        self._consumed: dict[tuple[str, Side], tuple[int, int]] = {}
        self._ids = itertools.count(1)

    async def place(self, order: OrderRequest) -> str:
        order_id = f"P{next(self._ids)}"
        self._orders[order_id] = _PaperOrder(order)
        self._try_fill(self._orders[order_id])
        return order_id

    async def status(self, order_id: str) -> OrderStatus:
        paper = self._orders[order_id]
        if paper.status.state == "open":
            self._try_fill(paper)
        return paper.status

    async def cancel(self, order_id: str) -> None:
        paper = self._orders[order_id]
        if paper.status.state == "open":
            paper.status.state = "cancelled"

    async def available_cash(self) -> Decimal | None:
        return None

    def _try_fill(self, paper: _PaperOrder) -> None:
        req = paper.request
        quote = self._quote_for(req.token)
        if quote is None:
            return
        remaining = req.qty - paper.status.filled_qty
        buy = req.side is Side.BUY
        levels = quote.asks if buy else quote.bids
        if not levels:
            best = quote.ask if buy else quote.bid
            levels = ((best, (quote.ask_qty if buy else quote.bid_qty) or 0),)
        if not self._check_depth:
            levels = ((levels[0][0], remaining),)

        # Depth on a given quote can be used once; it resets on the next tick.
        key = (req.token, req.side)
        quote_id, used = self._consumed.get(key, (id(quote), 0))
        if quote_id != id(quote):
            used = 0
        filled, notional, skip = 0, Decimal("0"), used
        for price, available in levels:
            if price <= 0 or (price > req.price if buy else price < req.price):
                break
            if skip >= available:
                skip -= available
                continue
            available -= skip
            skip = 0
            take = min(remaining - filled, available)
            if take > 0:
                filled += take
                notional += price * take
            if filled >= remaining:
                break
        if self._check_depth:
            self._consumed[key] = (id(quote), used + filled)
        if filled <= 0:
            return
        paper.notional += notional
        paper.status.filled_qty += filled
        paper.status.avg_price = paper.notional / paper.status.filled_qty
        if paper.status.filled_qty >= req.qty:
            paper.status.state = "complete"


SessionProvider = Callable[[], Awaitable[BrokerSession]]

_ANGEL_STATES: dict[str, OrderState] = {
    "complete": "complete",
    "rejected": "rejected",
    "cancelled": "cancelled",
}


class AngelLiveBroker:
    """Angel One SmartAPI orders. Limit orders only (SEBI algo requirement)."""

    name = "angel_one"

    def __init__(self, adapter: AngelOneBrokerAdapter, session: SessionProvider) -> None:
        self._adapter = adapter
        self._session = session
        self._unique_ids: dict[str, str] = {}

    async def _post(self, path: str, payload: dict[str, str]) -> dict[str, object]:
        session = await self._session()
        async with self._adapter.create_client() as client:
            resp = await client.post(path, json=payload, headers=self._headers(session))
        return self._body(resp)

    async def _get(self, path: str) -> dict[str, object]:
        session = await self._session()
        async with self._adapter.create_client() as client:
            resp = await client.get(path, headers=self._headers(session))
        return self._body(resp)

    def _headers(self, session: BrokerSession) -> dict[str, str]:
        return self._adapter._auth_headers(session)

    def _body(self, resp: httpx.Response) -> dict[str, object]:
        self._adapter._raise_for_status(resp)
        body: dict[str, object] = resp.json()
        if not body.get("status"):
            raise RuntimeError(f"Angel One: {body.get('message', 'order request failed')}")
        return body

    async def place(self, order: OrderRequest) -> str:
        body = await self._post(
            "/rest/secure/angelbroking/order/v1/placeOrder",
            {
                "variety": "NORMAL",
                "tradingsymbol": order.tradingsymbol,
                "symboltoken": order.token,
                "transactiontype": order.side.value,
                "exchange": order.exchange,
                "ordertype": "LIMIT",
                "producttype": order.product,
                "duration": "DAY",
                "price": str(order.price),
                "quantity": str(order.qty),
            },
        )
        data = _as_dict(body.get("data"))
        order_id = str(data["orderid"])
        if data.get("uniqueorderid"):
            self._unique_ids[order_id] = str(data["uniqueorderid"])
        log.info("algo.live_order_placed", order_id=order_id, symbol=order.tradingsymbol)
        return order_id

    async def status(self, order_id: str) -> OrderStatus:
        unique = self._unique_ids.get(order_id)
        if unique:
            body = await self._get(f"/rest/secure/angelbroking/order/v1/details/{unique}")
            row = _as_dict(body.get("data"))
        else:
            book = await self._get("/rest/secure/angelbroking/order/v1/getOrderBook")
            rows = book.get("data")
            row = next(
                (
                    _as_dict(r)
                    for r in (rows if isinstance(rows, list) else [])
                    if str(_as_dict(r).get("orderid")) == order_id
                ),
                {},
            )
        raw = str(row.get("status") or row.get("orderstatus") or "").lower()
        filled = int(Decimal(str(row.get("filledshares") or 0)))
        avg = Decimal(str(row.get("averageprice") or 0))
        return OrderStatus(
            state=_ANGEL_STATES.get(raw, "open"),
            filled_qty=filled,
            avg_price=avg,
            message=str(row.get("text") or ""),
        )

    async def cancel(self, order_id: str) -> None:
        await self._post(
            "/rest/secure/angelbroking/order/v1/cancelOrder",
            {"variety": "NORMAL", "orderid": order_id},
        )

    async def available_cash(self) -> Decimal | None:
        body = await self._get("/rest/secure/angelbroking/user/v1/getRMS")
        data = _as_dict(body.get("data"))
        value = data.get("availablecash") or data.get("net")
        return Decimal(str(value)) if value is not None else None


def _as_dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}
