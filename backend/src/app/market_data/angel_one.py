"""Angel One SmartAPI WebSocket Streaming 2.0 market-data provider.

Verified against smartapi.angelone.in/docs/WebSocket2:
- URL: wss://smartapisocket.angelone.in/smart-stream
- Auth headers: Authorization (jwt), x-api-key, x-client-code, x-feed-token
- Frames are binary, little-endian. LTP-mode packet is 51 bytes:
    [0]    subscription mode (int8)
    [1]    exchange type (int8)
    [2:27] token (25 bytes, null-terminated utf-8)
    [27:35] sequence number (int64 LE)
    [35:43] exchange timestamp (int64 LE, epoch ms)
    [43:51] LTP (int64 LE, in paise — divide by 100)
- Quote-mode packets are 123 bytes and include close at [115:123].
- Heartbeat: send text "ping" every 30s; server replies "pong".
- Limits: 1000 token subscriptions per session, 3 concurrent connections.
"""

import asyncio
import contextlib
import struct
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Callable, Mapping
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import websockets
from websockets.asyncio.client import ClientConnection

from app.brokers.base import BrokerSession, system_ssl_context
from app.logging import get_logger
from app.market_data.base import Tick

log = get_logger(__name__)

WS_URL = "wss://smartapisocket.angelone.in/smart-stream"
REST_LTP_URL = "https://apiconnect.angelone.in/rest/secure/angelbroking/market/v1/quote/"

MODE_LTP = 1
MODE_QUOTE = 2
EXCHANGE_TYPE_NSE_CM = 1
EXCHANGE_TYPE_NSE_FO = 2
EXCHANGE_TYPE_BSE_CM = 3
EXCHANGE_TYPE_BSE_FO = 4
EXCHANGE_TYPE_MCX_FO = 5
EXCHANGE_TYPE_CDE_FO = 13
EXCHANGE_TYPES = {
    "NSE": EXCHANGE_TYPE_NSE_CM,
    "NFO": EXCHANGE_TYPE_NSE_FO,
    "BSE": EXCHANGE_TYPE_BSE_CM,
    "BFO": EXCHANGE_TYPE_BSE_FO,
    "MCX": EXCHANGE_TYPE_MCX_FO,
    "CDS": EXCHANGE_TYPE_CDE_FO,
}

LTP_PACKET_SIZE = 51
QUOTE_PACKET_SIZE = 123
SNAP_QUOTE_PACKET_SIZE = 379

_HEARTBEAT_SECONDS = 30
_MAX_TOKENS_PER_SESSION = 1000


MODE_SNAP_QUOTE = 3
_BEST_FIVE_OFFSET = 147
_BEST_FIVE_ENTRY = 20


def parse_snap_quote_packet(frame: bytes) -> Tick | None:
    """Parse a 379-byte SnapQuote frame, including best-five depth.

    Depth block at [147:347]: 10 entries of 20 bytes each:
    flag int16 (1 = buy, 0 = sell), qty int64, price int64 (paise), orders int16.
    """
    if len(frame) < SNAP_QUOTE_PACKET_SIZE or frame[0] != MODE_SNAP_QUOTE:
        return None
    base = parse_ltp_packet(bytes([MODE_QUOTE]) + frame[1:QUOTE_PACKET_SIZE])
    if base is None:
        return None
    bids: list[tuple[Decimal, int]] = []
    asks: list[tuple[Decimal, int]] = []
    for i in range(10):
        offset = _BEST_FIVE_OFFSET + i * _BEST_FIVE_ENTRY
        flag, qty, price_paise, _orders = struct.unpack_from("<hqqh", frame, offset)
        if price_paise <= 0 or qty <= 0:
            continue
        level = (Decimal(price_paise) / Decimal("100"), int(qty))
        (bids if flag == 1 else asks).append(level)
    return Tick(
        instrument_token=base.instrument_token,
        ltp=base.ltp,
        received_at=base.received_at,
        prev_close=base.prev_close,
        best_bid=max((p for p, _ in bids), default=None),
        best_ask=min((p for p, _ in asks), default=None),
        bid_qty=sum(q for _, q in bids) if bids else None,
        ask_qty=sum(q for _, q in asks) if asks else None,
        bid_levels=tuple(sorted(bids, key=lambda lv: lv[0], reverse=True)),
        ask_levels=tuple(sorted(asks, key=lambda lv: lv[0])),
    )


def parse_packet(frame: bytes) -> Tick | None:
    if frame and frame[0] == MODE_SNAP_QUOTE:
        return parse_snap_quote_packet(frame)
    return parse_ltp_packet(frame)


def parse_ltp_packet(frame: bytes) -> Tick | None:
    """Parse one LTP or Quote frame. Returns None for unparseable frames."""
    if len(frame) < LTP_PACKET_SIZE:
        return None
    mode = frame[0]
    if mode not in (MODE_LTP, MODE_QUOTE):
        return None
    if mode == MODE_QUOTE and len(frame) < QUOTE_PACKET_SIZE:
        return None
    token_raw = frame[2:27]
    token = token_raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
    ltp_paise = struct.unpack_from("<q", frame, 43)[0]
    close_paise = struct.unpack_from("<q", frame, 115)[0] if mode == MODE_QUOTE else None
    return Tick(
        instrument_token=token,
        ltp=Decimal(ltp_paise) / Decimal("100"),
        received_at=datetime.now(UTC),
        prev_close=Decimal(close_paise) / Decimal("100")
        if close_paise is not None
        else None,
    )


class AngelOneMarketDataProvider:
    def __init__(
        self,
        api_key: str,
        client_code: str,
        session: BrokerSession,
        exchange_by_token: Mapping[str, str] | None = None,
        proxy_url: str | None = None,
        mode: int = MODE_QUOTE,
    ) -> None:
        self._mode = mode
        self._api_key = api_key
        self._client_code = client_code
        self._session = session
        self._exchange_by_token = dict(exchange_by_token or {})
        self._proxy_url = proxy_url
        self._ws: ClientConnection | None = None
        self._subscribed: set[str] = set()
        # Survives reconnects: every token's mode, re-subscribed on connect().
        self._token_modes: dict[str, int] = {}
        # Tokens added via subscribe_side(): delivered to listeners only.
        self._side_only: set[str] = set()
        self._listeners: list[Callable[[Tick], None]] = []
        self._queue: asyncio.Queue[Tick | None] = asyncio.Queue(maxsize=10_000)
        self._reader_task: asyncio.Task[None] | None = None
        self._heartbeat_task: asyncio.Task[None] | None = None

    @property
    def connected(self) -> bool:
        return self._ws is not None

    async def connect(self) -> None:
        if not self._session.feed_token:
            raise ValueError("Angel One feed token is required for market data.")
        self._queue = asyncio.Queue(maxsize=10_000)
        self._subscribed.clear()
        headers = {
            "Authorization": self._session.access_token,
            "x-api-key": self._api_key,
            "x-client-code": self._client_code,
            "x-feed-token": self._session.feed_token,
        }
        self._ws = await websockets.connect(
            WS_URL,
            additional_headers=headers,
            ping_interval=None,
            ssl=system_ssl_context(),
        )
        self._reader_task = asyncio.create_task(self._read_loop())
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        if self._token_modes:
            await self._subscribe_modes(dict(self._token_modes))
        log.info("market_data.connected", provider="angel_one")

    async def subscribe(self, tokens: list[str]) -> None:
        self._side_only.difference_update(tokens)
        new = {t: self._mode for t in tokens if t not in self._subscribed}
        await self._subscribe_modes(new)

    async def subscribe_side(
        self,
        tokens: Mapping[str, str],
        mode: int,
        listener: Callable[[Tick], None],
    ) -> None:
        """Share this connection with another consumer (the algo engine).

        `tokens` maps token -> exchange. Ticks for these tokens go to
        `listener` only, unless the token is also a regular subscription.
        """
        if listener not in self._listeners:
            self._listeners.append(listener)
        self._exchange_by_token.update(tokens)
        self._side_only.update(t for t in tokens if self._token_modes.get(t) is None)
        # Upgrade to the richer mode if a token is already streamed in a lower one.
        changed = {t: mode for t in tokens if self._token_modes.get(t, 0) < mode}
        resubscribe = [t for t in changed if t in self._subscribed]
        if resubscribe:
            await self._send(action=0, tokens=resubscribe)
            self._subscribed.difference_update(resubscribe)
        await self._subscribe_modes(changed)

    async def unsubscribe_side(self, tokens: list[str]) -> None:
        await self.unsubscribe([t for t in tokens if t in self._side_only])

    async def _subscribe_modes(self, token_modes: Mapping[str, int]) -> None:
        new = {t: m for t, m in token_modes.items() if t not in self._subscribed}
        self._token_modes.update(token_modes)
        if not new or self._ws is None:
            return
        if len(self._subscribed) + len(new) > _MAX_TOKENS_PER_SESSION:
            raise ValueError("Angel One subscription quota (1000) would be exceeded.")
        by_mode: dict[int, list[str]] = defaultdict(list)
        for token, mode in new.items():
            by_mode[mode].append(token)
        for mode, mode_tokens in by_mode.items():
            await self._send(action=1, tokens=mode_tokens, mode=mode)
            self._subscribed.update(mode_tokens)

    async def unsubscribe(self, tokens: list[str]) -> None:
        by_mode: dict[int, list[str]] = defaultdict(list)
        for token in tokens:
            mode = self._token_modes.pop(token, self._mode)
            self._side_only.discard(token)
            if token in self._subscribed:
                by_mode[mode].append(token)
        for mode, mode_tokens in by_mode.items():
            if self._ws is not None:
                await self._send(action=0, tokens=mode_tokens, mode=mode)
            self._subscribed.difference_update(mode_tokens)

    async def get_ltp(self, tokens: list[str]) -> dict[str, Decimal]:
        """REST fallback quote for one-off LTP (used when the WS is down)."""
        if not tokens:
            return {}
        exchange_tokens: dict[str, list[str]] = defaultdict(list)
        for token in tokens:
            exchange_tokens[self._exchange_by_token.get(token, "NSE")].append(token)
        payload = {"mode": "LTP", "exchangeTokens": dict(exchange_tokens)}
        async with httpx.AsyncClient(
            timeout=15, proxy=self._proxy_url, verify=system_ssl_context()
        ) as client:
            resp = await client.post(
                REST_LTP_URL,
                json=payload,
                headers={
                    "Authorization": f"Bearer {self._session.access_token}",
                    "X-PrivateKey": self._api_key,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "X-UserType": "USER",
                    "X-SourceID": "WEB",
                    "X-ClientLocalIP": "127.0.0.1",
                    "X-ClientPublicIP": "127.0.0.1",
                    "X-MACAddress": "00:00:00:00:00:00",
                },
            )
        resp.raise_for_status()
        body = resp.json()
        result: dict[str, Decimal] = {}
        for row in (body.get("data") or {}).get("fetched") or []:
            token = str(row.get("symbolToken", ""))
            if token and row.get("ltp") is not None:
                result[token] = Decimal(str(row["ltp"]))
        return result

    async def stream(self) -> AsyncIterator[Tick]:
        while True:
            tick = await self._queue.get()
            if tick is None:
                return
            yield tick

    async def close(self) -> None:
        for task in (self._reader_task, self._heartbeat_task):
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._reader_task = None
        self._heartbeat_task = None
        if self._ws:
            await self._ws.close()
            self._ws = None
        self._subscribed.clear()
        log.info("market_data.closed", provider="angel_one")

    async def _send(self, *, action: int, tokens: list[str], mode: int | None = None) -> None:
        if not tokens:
            return
        if self._ws is None:
            raise ConnectionError("market data websocket is not connected")
        grouped: dict[int, list[str]] = defaultdict(list)
        for token in tokens:
            exchange = self._exchange_by_token.get(token, "NSE")
            exchange_type = EXCHANGE_TYPES.get(exchange)
            if exchange_type is None:
                continue
            grouped[exchange_type].append(token)
        payload = {
            "correlationID": uuid.uuid4().hex[:10],
            "action": action,
            "params": {
                "mode": mode or self._token_modes.get(tokens[0], self._mode),
                "tokenList": [
                    {"exchangeType": exchange_type, "tokens": exchange_tokens}
                    for exchange_type, exchange_tokens in grouped.items()
                ],
            },
        }
        import json

        await self._ws.send(json.dumps(payload))

    async def _read_loop(self) -> None:
        ws = self._ws
        if ws is None:
            return
        try:
            async for frame in ws:
                if isinstance(frame, bytes):
                    tick = parse_packet(frame)
                    if tick is None:
                        continue
                    for listener in self._listeners:
                        try:
                            listener(tick)
                        except Exception as exc:
                            log.warning("market_data.listener_error", detail=str(exc)[:200])
                    if tick.instrument_token not in self._side_only:
                        with contextlib.suppress(asyncio.QueueFull):
                            self._queue.put_nowait(tick)
        except websockets.ConnectionClosed:
            log.warning("market_data.ws_closed", provider="angel_one")
        except Exception as exc:
            log.error("market_data.read_error", detail=str(exc)[:200])
        finally:
            self._ws = None
            with contextlib.suppress(asyncio.QueueFull):
                self._queue.put_nowait(None)

    async def _heartbeat_loop(self) -> None:
        while True:
            await asyncio.sleep(_HEARTBEAT_SECONDS)
            if self._ws is not None:
                with contextlib.suppress(Exception):
                    await self._ws.send("ping")
