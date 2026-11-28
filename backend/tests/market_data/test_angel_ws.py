"""Binary packet parsing for Angel One WebSocket 2.0.

Packet layout (LTP mode, 51 bytes, little-endian), verified against docs:
mode(1) exchange(1) token(25) sequence(8) timestamp(8) ltp_paise(8)
"""

import asyncio
import json
import struct
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from app.brokers.base import BrokerSession
from app.market_data.angel_one import AngelOneMarketDataProvider, parse_ltp_packet
from app.market_data.base import Tick
from app.services.live_prices import _consume, _index_instrument_master


def build_ltp_frame(token: str, ltp_paise: int, mode: int = 1, exchange: int = 1) -> bytes:
    token_bytes = token.encode()[:24]
    token_field = token_bytes + b"\x00" * (25 - len(token_bytes))
    frame = bytes([mode, exchange])
    frame += token_field
    frame += struct.pack("<q", 123456789)  # sequence
    frame += struct.pack("<q", 1725000000000)  # exchange timestamp ms
    frame += struct.pack("<q", ltp_paise)
    assert len(frame) == 51
    return frame


def build_quote_frame(
    token: str, ltp_paise: int, close_paise: int, exchange: int = 1
) -> bytes:
    frame = bytearray(123)
    frame[0] = 2
    frame[1] = exchange
    token_bytes = token.encode()[:24]
    frame[2:27] = token_bytes + b"\x00" * (25 - len(token_bytes))
    struct.pack_into("<q", frame, 27, 123456789)
    struct.pack_into("<q", frame, 35, 1725000000000)
    struct.pack_into("<q", frame, 43, ltp_paise)
    struct.pack_into("<q", frame, 115, close_paise)
    return bytes(frame)


class TestParseLtpPacket:
    def test_parses_documented_layout(self) -> None:
        # RELIANCE at 1425.20 -> 142520 paise.
        tick = parse_ltp_packet(build_ltp_frame("2885", 142520))
        assert tick is not None
        assert tick.instrument_token == "2885"
        assert tick.ltp == Decimal("1425.20")

    def test_paise_conversion(self) -> None:
        tick = parse_ltp_packet(build_ltp_frame("3499", 13015))
        assert tick is not None
        assert tick.ltp == Decimal("130.15")

    def test_fractional_paise(self) -> None:
        # 762.45 -> 76245 paise; verify exact Decimal, no float contamination.
        tick = parse_ltp_packet(build_ltp_frame("128028676", 76245))
        assert tick is not None
        assert tick.ltp == Decimal("762.45")

    def test_quote_mode_includes_previous_close(self) -> None:
        tick = parse_ltp_packet(build_quote_frame("4914177", 51695, 51200))
        assert tick is not None
        assert tick.ltp == Decimal("516.95")
        assert tick.prev_close == Decimal("512.00")

    def test_unsupported_mode_is_ignored(self) -> None:
        assert parse_ltp_packet(build_ltp_frame("2885", 142520, mode=3)) is None

    def test_short_frame_is_ignored(self) -> None:
        assert parse_ltp_packet(b"\x01\x01") is None

    def test_token_with_null_terminator(self) -> None:
        tick = parse_ltp_packet(build_ltp_frame("10626", 155000))
        assert tick is not None
        assert tick.instrument_token == "10626"


async def test_subscriptions_are_grouped_by_exchange() -> None:
    provider = AngelOneMarketDataProvider(
        api_key="key",
        client_code="client",
        session=BrokerSession(access_token="jwt", feed_token="feed"),
        exchange_by_token={"101": "NSE", "202": "BSE"},
    )
    ws = AsyncMock()
    provider._ws = ws

    await provider.subscribe(["101", "202"])

    payload = json.loads(ws.send.await_args.args[0])
    assert payload["params"]["mode"] == 2
    assert payload["params"]["tokenList"] == [
        {"exchangeType": 1, "tokens": ["101"]},
        {"exchangeType": 3, "tokens": ["202"]},
    ]


async def test_consumer_reconnects_and_resubscribes_after_stream_closes() -> None:
    resumed = asyncio.Event()

    class ReconnectingProvider:
        def __init__(self) -> None:
            self.stream_count = 0
            self.connect_count = 0
            self.close_count = 0
            self.subscriptions: list[list[str]] = []

        async def stream(self):
            self.stream_count += 1
            if self.stream_count == 1:
                return
            yield Tick(
                instrument_token="101",
                ltp=Decimal("515.15"),
                prev_close=Decimal("510.75"),
                received_at=datetime.now(UTC),
            )
            await asyncio.Future()

        async def connect(self) -> None:
            self.connect_count += 1

        async def subscribe(self, tokens: list[str]) -> None:
            self.subscriptions.append(tokens)

        async def close(self) -> None:
            self.close_count += 1

    provider = ReconnectingProvider()
    valuation = AsyncMock()
    valuation.apply_tick.side_effect = lambda _: resumed.set()
    positions = AsyncMock()
    positions.apply_tick.return_value = []
    statuses: list[bool] = []
    task = asyncio.create_task(
        _consume(
            provider,
            valuation,
            positions,
            statuses.append,
            None,
            tokens=["101"],
            initial_retry_delay=0,
        )
    )

    await asyncio.wait_for(resumed.wait(), timeout=1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert provider.close_count == 1
    assert provider.connect_count == 1
    assert provider.subscriptions == [["101"]]
    assert statuses == [False, True, False]
    valuation.apply_tick.assert_awaited_once()


async def test_consumer_retries_when_initial_connection_failed() -> None:
    resumed = asyncio.Event()

    class InitiallyDisconnectedProvider:
        def __init__(self) -> None:
            self.connect_count = 0
            self.subscriptions: list[list[str]] = []

        async def stream(self):
            yield Tick(
                instrument_token="101",
                ltp=Decimal("515.15"),
                prev_close=Decimal("510.75"),
                received_at=datetime.now(UTC),
            )
            await asyncio.Future()

        async def connect(self) -> None:
            self.connect_count += 1

        async def subscribe(self, tokens: list[str]) -> None:
            self.subscriptions.append(tokens)

        async def close(self) -> None:
            pass

    provider = InitiallyDisconnectedProvider()
    valuation = AsyncMock()
    valuation.apply_tick.side_effect = lambda _: resumed.set()
    positions = AsyncMock()
    positions.apply_tick.return_value = []
    statuses: list[bool] = []
    task = asyncio.create_task(
        _consume(
            provider,
            valuation,
            positions,
            statuses.append,
            None,
            tokens=["101"],
            initial_retry_delay=0,
            initially_connected=False,
        )
    )

    await asyncio.wait_for(resumed.wait(), timeout=1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert provider.connect_count == 1
    assert provider.subscriptions == [["101"]]
    assert statuses == [True, False]
    valuation.apply_tick.assert_awaited_once()


def test_instrument_master_indexes_equities_by_exchange_and_normalized_symbol() -> None:
    lookup = _index_instrument_master(
        [
            {"token": "101", "symbol": "SBIN-EQ", "exch_seg": "NSE"},
            {"token": "202", "symbol": "500112", "exch_seg": "BSE"},
            {"token": "303", "symbol": "NIFTY26SEPFUT", "exch_seg": "NFO"},
            {"token": "404", "symbol": "UNKNOWN", "exch_seg": "NCX"},
        ]
    )
    assert lookup == {
        ("NSE", "SBIN"): ("101", "SBIN-EQ"),
        ("BSE", "500112"): ("202", "500112"),
        ("NFO", "NIFTY26SEPFUT"): ("303", "NIFTY26SEPFUT"),
    }


def test_instrument_master_drops_ambiguous_symbols() -> None:
    lookup = _index_instrument_master(
        [
            {"token": "101", "symbol": "DUPLICATE-EQ", "exch_seg": "NSE"},
            {"token": "102", "symbol": "DUPLICATE", "exch_seg": "NSE"},
        ]
    )
    assert ("NSE", "DUPLICATE") not in lookup




def test_exchange_style_derivatives_match_angel_symbols() -> None:
    from app.services.live_prices import index_derivatives, match_exchange_style_derivative

    def row(token: str, symbol: str, name: str, expiry: str, kind: str, strike: str = "-1"):
        return {"token": token, "symbol": symbol, "name": name, "expiry": expiry,
                "strike": strike, "instrumenttype": kind, "exch_seg": "NFO"}

    index = index_derivatives([
        row("1", "MUTHOOTFIN29DEC26FUT", "MUTHOOTFIN", "29DEC2026", "FUTSTK"),
        row("2", "MUTHOOTFIN25JAN27FUT", "MUTHOOTFIN", "25JAN2027", "FUTSTK"),
        row("3", "NIFTY01DEC2625000CE", "NIFTY", "01DEC2026", "OPTIDX", "2500000.000000"),
        row("4", "NIFTY29DEC2625000CE", "NIFTY", "29DEC2026", "OPTIDX", "2500000.000000"),
        row("5", "NIFTY29DEC2625000PE", "NIFTY", "29DEC2026", "OPTIDX", "2500000.000000"),
    ])

    def match(symbol: str):
        return match_exchange_style_derivative(index, "NFO", symbol)

    assert match("MUTHOOTFIN27JANFUT") == ("2", "MUTHOOTFIN25JAN27FUT")
    assert match("NIFTY26DEC25000CE") == ("4", "NIFTY29DEC2625000CE")  # monthly = last expiry
    assert match("NIFTY26DEC25000PE") == ("5", "NIFTY29DEC2625000PE")
    assert match("NIFTY26D0125000CE") == ("3", "NIFTY01DEC2625000CE")  # weekly
    assert match("NIFTY26DEC26000CE") is None
    assert match_exchange_style_derivative(index, "NSE", "MUTHOOTFIN27JANFUT") is None
