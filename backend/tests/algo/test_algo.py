"""Cash-futures arbitrage: costs, strategy maths, risk, execution, backtest."""

import gzip
import struct
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.algo.backtest import recording_frames, run_backtest
from app.algo.broker import OrderRequest, OrderStatus, PaperBroker
from app.algo.config import AlgoConfig
from app.algo.costs import Segment, Side, arb_round_trip_cost, leg_cost
from app.algo.executor import PairExecutor, round_to_tick
from app.algo.instruments import build_pairs
from app.algo.models import ArbPair, Quote
from app.algo.recorder import record, recording_path
from app.algo.risk import RiskState, approve
from app.algo.strategy import OpenLegs, evaluate, exit_reason, mark_to_market
from app.market_data.angel_one import parse_packet

D = Decimal
PAIR = ArbPair(
    symbol="XYZ",
    expiry=date(2026, 11, 29),
    lot_size=1500,
    spot_token="1",
    spot_symbol="XYZ-EQ",
    fut_token="2",
    fut_symbol="XYZ26NOVFUT",
)
TODAY = date(2026, 11, 9)  # 20 days to expiry


def q(bid: str, ask: str, depth: int = 10_000) -> Quote:
    return Quote(D(bid), D(ask), depth, depth)


class TestCosts:
    def test_delivery_buy_has_stt_and_stamp(self) -> None:
        cost = leg_cost(Segment.EQUITY_DELIVERY, Side.BUY, D("750000"), TODAY)
        assert cost.stt == D("750")
        assert cost.stamp == D("112.5")
        assert cost.brokerage == D("20")
        assert cost.dp == 0

    def test_futures_stt_only_on_sell_and_dated(self) -> None:
        assert leg_cost(Segment.FUTURES, Side.BUY, D("1000000"), TODAY).stt == 0
        old = leg_cost(Segment.FUTURES, Side.SELL, D("1000000"), date(2024, 9, 1)).stt
        new = leg_cost(Segment.FUTURES, Side.SELL, D("1000000"), date(2025, 1, 1)).stt
        assert (old, new) == (D("125"), D("200"))

    @given(st.decimals(min_value=1, max_value=10_000, places=2), st.integers(1, 5000))
    def test_round_trip_cost_positive(self, price: Decimal, qty: int) -> None:
        cost = arb_round_trip_cost(
            qty=qty, spot_entry=price, fut_entry=price, spot_exit=price, fut_exit=price, on=TODAY
        )
        assert cost > 0


class TestStrategy:
    def test_worked_example_is_tradable(self) -> None:
        cfg = AlgoConfig(capital=D("1000000"))
        opp = evaluate(PAIR, q("499.95", "500.00"), q("505.00", "505.05"), TODAY, cfg)
        assert opp.days_to_expiry == 20
        assert opp.basis == D("5.00")
        assert opp.gross_pnl == D("7500.00")
        assert opp.excess > 0
        assert D("8") < opp.annual_return_pct < D("12")
        assert opp.tradable, opp.reasons

    def test_thin_basis_not_tradable(self) -> None:
        opp = evaluate(PAIR, q("499.95", "500.00"), q("503.50", "503.55"), TODAY, AlgoConfig())
        assert not opp.tradable
        assert any(r.startswith("Below") for r in opp.reasons)

    def test_reasons_spread_depth_capital(self) -> None:
        cfg = AlgoConfig(capital=D("200000"))
        opp = evaluate(PAIR, q("499", "500", depth=10), q("505", "506"), TODAY, cfg)
        assert {"Wide spread", "Low liquidity", "Too much capital"} <= set(opp.reasons)

    @given(st.decimals(min_value=50, max_value=5000, places=2))
    def test_pnl_is_market_neutral(self, final: Decimal) -> None:
        legs = OpenLegs(PAIR.expiry, 1500, D("500"), D("505"))
        pnl = mark_to_market(legs, Quote(final, final), Quote(final, final))
        assert pnl == D("7500")

    def test_exit_rules(self) -> None:
        cfg = AlgoConfig()
        legs = OpenLegs(PAIR.expiry, 1500, D("500"), D("505"))
        mid = datetime(2026, 11, 15, 11, 0)
        assert exit_reason(legs, q("510", "510.05"), q("515", "515.05"), mid, cfg) is None
        assert exit_reason(legs, q("510", "510.05"), q("510.2", "510.25"), mid, cfg) == (
            "low_remaining"
        )
        assert exit_reason(legs, q("510", "510.05"), q("509.9", "509.95"), mid, cfg) == (
            "converged"
        )
        expiry_day = datetime(2026, 11, 29, 14, 31)
        assert exit_reason(legs, q("510", "510.05"), q("515", "515.05"), expiry_day, cfg) == (
            "expiry"
        )
        kill = cfg.model_copy(update={"kill_switch": True})
        assert exit_reason(legs, q("510", "510.05"), q("515", "515.05"), mid, kill) == (
            "kill_switch"
        )


class TestRisk:
    def opp(self):  # type: ignore[no-untyped-def]
        cfg = AlgoConfig(capital=D("1000000"))
        return evaluate(PAIR, q("499.95", "500.00"), q("505.00", "505.05"), TODAY, cfg)

    def test_disabled_and_kill(self) -> None:
        assert not approve(self.opp(), RiskState(), AlgoConfig()).approved
        cfg = AlgoConfig(enabled=True, kill_switch=True)
        assert approve(self.opp(), RiskState(), cfg).reason == "Kill switch on"

    def test_limits(self) -> None:
        cfg = AlgoConfig(enabled=True, capital=D("1000000"))
        assert approve(self.opp(), RiskState(), cfg).approved
        assert not approve(self.opp(), RiskState(day_realized_pnl=D("-6000")), cfg).approved
        assert not approve(self.opp(), RiskState(open_trades=2), cfg).approved
        assert not approve(self.opp(), RiskState(open_symbols=frozenset({"XYZ"})), cfg).approved
        assert not approve(self.opp(), RiskState(capital_in_use=D("500000")), cfg).approved
        assert not approve(self.opp(), RiskState(broker_available_cash=D("100000")), cfg).approved


class TestExecutor:
    def test_round_to_tick(self) -> None:
        assert round_to_tick(D("500.01"), D("0.05"), Side.BUY) == D("500.05")
        assert round_to_tick(D("500.04"), D("0.05"), Side.SELL) == D("500.00")

    async def test_paper_entry_and_exit(self) -> None:
        quotes = {"1": q("499.95", "500.00"), "2": q("505.00", "505.05")}
        cfg = AlgoConfig(fut_leg_timeout_sec=0, spot_leg_timeout_sec=0)
        ex = PairExecutor(PaperBroker(quotes.get), quotes.get, cfg, poll_seconds=0)
        entry = await ex.enter(PAIR, 1500)
        assert entry.status == "open"
        assert entry.fut.avg_price == D("505.00")
        assert entry.spot.avg_price == D("500.00")
        assert [o.leg for o in entry.orders] == ["fut", "spot"]
        quotes.update({"1": q("510.00", "510.05"), "2": q("510.10", "510.15")})
        exit_ = await ex.exit(PAIR, 1500)
        assert exit_.status == "closed"
        assert [o.leg for o in exit_.orders] == ["fut", "spot"]

    async def test_unwinds_futures_when_stock_leg_fails(self) -> None:
        quotes = {"1": q("499.95", "500.00", depth=0), "2": q("505.00", "505.05")}
        cfg = AlgoConfig(fut_leg_timeout_sec=0, spot_leg_timeout_sec=0)
        ex = PairExecutor(PaperBroker(quotes.get), quotes.get, cfg, poll_seconds=0)
        result = await ex.enter(PAIR, 1500)
        assert result.status == "unwound"
        assert result.unwind is not None
        assert result.unwind.filled_qty == 1500

    async def test_partial_stock_fill_unwinds_excess(self) -> None:
        quotes = {"1": q("499.95", "500.00", depth=1000), "2": q("505.00", "505.05")}
        cfg = AlgoConfig(fut_leg_timeout_sec=0, spot_leg_timeout_sec=0, max_reprice_attempts=1)
        ex = PairExecutor(PaperBroker(quotes.get), quotes.get, cfg, poll_seconds=0)
        result = await ex.enter(PAIR, 1500)
        assert result.status == "open"
        assert result.qty == 1000
        assert result.unwind is not None and result.unwind.filled_qty == 500

    async def test_paper_limit_not_crossing_stays_open(self) -> None:
        quotes = {"1": q("100", "101")}
        broker = PaperBroker(quotes.get)
        oid = await broker.place(
            OrderRequest("NSE", "X-EQ", "1", Side.BUY, 10, D("100.5"), "DELIVERY")
        )
        assert (await broker.status(oid)) == OrderStatus("open")


class TestInstruments:
    def test_pairs_nearest_two_expiries(self) -> None:
        rows = [
            {"token": "11", "symbol": "XYZ-EQ", "name": "XYZ", "exch_seg": "NSE",
             "instrumenttype": "", "tick_size": "5.000000"},
            *[
                {"token": t, "symbol": f"XYZ{e}FUT", "name": "XYZ", "exch_seg": "NFO",
                 "instrumenttype": "FUTSTK", "expiry": e, "lotsize": "1500"}
                for t, e in (("21", "24NOV2026"), ("22", "29DEC2026"), ("23", "26JAN2027"),
                             ("20", "27OCT2026"))
            ],
            {"token": "31", "symbol": "NIFTY24NOVFUT", "name": "NIFTY", "exch_seg": "NFO",
             "instrumenttype": "FUTIDX", "expiry": "24NOV2026", "lotsize": "75"},
        ]  # fmt: skip
        pairs = build_pairs(rows, TODAY)
        assert [(p.fut_token, p.lot_size) for p in pairs] == [("21", 1500), ("22", 1500)]
        assert pairs[0].tick_size == D("0.05")


def test_snap_quote_depth_parsing() -> None:
    frame = bytearray(379)
    frame[0], frame[1] = 3, 1
    frame[2:4] = b"11"
    struct.pack_into("<q", frame, 43, 50000)
    levels = [(1, 100, 49995), (1, 200, 49990), (0, 300, 50000), (0, 50, 50005)]
    for i, (flag, qty, price) in enumerate(levels):
        struct.pack_into("<hqqh", frame, 147 + i * 20, flag, qty, price, 3)
    tick = parse_packet(bytes(frame))
    assert tick is not None
    assert (tick.best_bid, tick.best_ask) == (D("499.95"), D("500.00"))
    assert (tick.bid_qty, tick.ask_qty) == (300, 350)


async def test_backtest_on_recording(tmp_path: Path) -> None:
    times = [datetime(2026, 11, 9, 10, 0), datetime(2026, 11, 9, 11, 0)]
    await record(times[0], [(PAIR, q("499.95", "500.00"), q("505.00", "505.05"))], tmp_path)
    await record(times[1], [(PAIR, q("509.95", "510.00"), q("510.20", "510.25"))], tmp_path)
    path = recording_path(times[0].date(), tmp_path)
    with gzip.open(path, "rt") as fh:
        assert fh.readline().startswith("ts,symbol")
    result = await run_backtest(
        recording_frames([path]), AlgoConfig(capital=D("1000000")), intraday=True
    )
    assert result.summary["trades"] == 1
    trade = result.trades[0]
    assert trade.exit_reason == "low_remaining"
    assert D(trade.net_pnl) > 0
    assert result.summary["open_at_end"] == 0


@pytest.mark.parametrize("mode", ["paper", "live"])
def test_config_round_trip(mode: str) -> None:
    cfg = AlgoConfig(mode=mode)  # type: ignore[arg-type]
    assert AlgoConfig.model_validate_json(cfg.model_dump_json()) == cfg


def test_deployment_metrics() -> None:
    from app.algo.backtest import _deployment_metrics

    cfg = AlgoConfig(capital=D("500000"), idle_cash_yield_pct=D("6.5"), settlement_buffer_days=1)
    m = _deployment_metrics(
        cfg, exposure=[(400000.0, 10), (400000.0, 20)], net_pnl=10000.0, span_days=365
    )
    # 10,000 / (400k x 30 days) x 365
    assert m["in_trade_annual_return_pct"] == pytest.approx(30.42, abs=0.01)
    # 12M capital-days / (500k x 365)
    assert m["capital_utilisation_pct"] == pytest.approx(6.58, abs=0.01)
    # idle = 500k*365 - 400k*(12+22) capital-days, at 6.5%
    idle = (500000 * 365 - 400000 * 34) * 0.065 / 365
    assert m["idle_interest"] == pytest.approx(idle, abs=0.01)
    assert m["blended_cagr_pct"] == pytest.approx((10000 + idle) / 500000 * 100, abs=0.001)


class TestMarketFilters:
    def cfg(self) -> AlgoConfig:
        return AlgoConfig(capital=D("1000000"))

    def good(self, flags=None):  # type: ignore[no-untyped-def]
        return evaluate(
            PAIR, q("499.95", "500.00"), q("505.00", "505.05"), TODAY, self.cfg(), flags=flags
        )

    def test_clean_flags_allow_trade(self) -> None:
        from app.algo.market_events import MarketFlags

        assert self.good(MarketFlags()).tradable

    def test_fno_ban_blocks(self) -> None:
        from app.algo.market_events import MarketFlags

        assert "F&O ban" in self.good(MarketFlags(banned=frozenset({"XYZ"}))).reasons

    def test_unknown_ban_list_blocks(self) -> None:
        from app.algo.market_events import MarketFlags

        assert "Ban list unavailable" in self.good(MarketFlags(banned=None)).reasons

    def test_corporate_action_before_expiry_blocks(self) -> None:
        from app.algo.market_events import CorporateAction, MarketFlags

        before = CorporateAction("XYZ", date(2026, 11, 20), "Dividend - Rs 5 Per Share")
        after = CorporateAction("XYZ", date(2026, 12, 5), "Bonus 1:1")
        blocked = self.good(MarketFlags(actions={"XYZ": [before]}))
        assert any(r.startswith("Corporate action 20-Nov") for r in blocked.reasons)
        assert self.good(MarketFlags(actions={"XYZ": [after]})).tradable

    def test_outlier_gap_blocks(self) -> None:
        opp = evaluate(PAIR, q("499.95", "500.00"), q("515.00", "515.05"), TODAY, self.cfg())
        assert "Outlier gap" in opp.reasons

    def test_parsers(self) -> None:
        from app.algo.market_events import parse_actions, parse_ban_file

        text = "Securities in Ban For Trade Date 09-OCT-2026:\n1,AMBUJACEM\n2,BANDHANBNK\n"
        assert parse_ban_file(text) == {"AMBUJACEM", "BANDHANBNK"}
        assert parse_ban_file("Securities in Ban For Trade Date 09-OCT-2026:\n") == frozenset()
        rows = [
            {"symbol": "abc", "exDate": "03-Aug-2026", "series": "EQ", "subject": "Dividend"},
            {"symbol": "XYZ", "exDate": "-", "series": "EQ", "subject": "AGM"},
            {"symbol": "BE1", "exDate": "03-Aug-2026", "series": "BE", "subject": "Split"},
        ]
        assert [(a.symbol, a.ex_date) for a in parse_actions(rows)] == [("ABC", date(2026, 8, 3))]


class TestSmarterExit:
    """The worked examples: entered at a Rs 5 gap on a Rs 500 stock."""

    legs = OpenLegs(date(2026, 11, 29), 1500, D("500"), D("505"))

    def reason(self, gap: str, on: date) -> str | None:
        spot = q("499.95", "500")
        fut = q(str(D("499.95") + D(gap) - D("0.05")), str(D("499.95") + D(gap)))
        return exit_reason(
            self.legs,
            spot,
            fut,
            datetime.combine(on, datetime.min.time().replace(hour=11)),
            AlgoConfig(),
        )

    def test_hold_while_remaining_beats_hurdle(self) -> None:
        assert self.reason("2.50", date(2026, 11, 14)) is None  # 0.5% x 365/15 = 12.2%

    def test_exit_when_remaining_below_hurdle(self) -> None:
        assert self.reason("1.00", date(2026, 11, 19)) == "low_remaining"  # 7.3%

    def test_hold_small_gap_close_to_expiry(self) -> None:
        assert self.reason("0.40", date(2026, 11, 27)) is None  # 0.08% x 365/2 = 14.6%


class TestDepth:
    def book(self) -> Quote:
        return Quote(
            D("499.90"), D("500.00"), 2000, 2000,
            bids=((D("499.90"), 1000), (D("499.80"), 1000)),
            asks=((D("500.00"), 1000), (D("500.20"), 1000)),
        )  # fmt: skip

    def test_full_lot_average_price(self) -> None:
        book = self.book()
        assert book.buy_price(1500) == (D("500.00") * 1000 + D("500.20") * 500) / 1500
        assert book.worst_price(book.asks, 1500) == D("500.20")
        assert book.avg_price(book.asks, 2500) is None

    def test_evaluate_uses_full_lot_prices(self) -> None:
        fut = Quote(
            D("505.00"), D("505.05"), 2000, 2000,
            bids=((D("505.00"), 500), (D("504.50"), 1500)),
            asks=((D("505.05"), 2000),),
        )  # fmt: skip
        opp = evaluate(PAIR, self.book(), fut, TODAY, AlgoConfig(capital=D("1000000")))
        expected_fut = (D("505.00") * 500 + D("504.50") * 1000) / 1500
        assert opp.basis == expected_fut - self.book().buy_price(1500)

    def test_thin_book_is_low_liquidity(self) -> None:
        thin = Quote(D("499.9"), D("500"), 100, 100, asks=((D("500"), 100),))
        opp = evaluate(PAIR, thin, q("505", "505.05"), TODAY, AlgoConfig())
        assert "Low liquidity" in opp.reasons

    async def test_paper_fill_walks_the_book(self) -> None:
        quotes = {"1": self.book()}
        broker = PaperBroker(quotes.get)
        oid = await broker.place(
            OrderRequest("NSE", "XYZ-EQ", "1", Side.BUY, 1500, D("500.20"), "DELIVERY")
        )
        status = await broker.status(oid)
        assert status.state == "complete"
        assert status.avg_price == self.book().buy_price(1500)
        # Same quote again: its depth is used up until a new tick arrives.
        oid2 = await broker.place(
            OrderRequest("NSE", "XYZ-EQ", "1", Side.BUY, 1000, D("500.20"), "DELIVERY")
        )
        assert (await broker.status(oid2)).filled_qty == 500

    async def test_limit_price_covers_full_lot(self) -> None:
        quotes = {"1": self.book(), "2": q("505", "505.05")}
        cfg = AlgoConfig(fut_leg_timeout_sec=0, spot_leg_timeout_sec=0)
        ex = PairExecutor(PaperBroker(quotes.get), quotes.get, cfg, poll_seconds=0)
        result = await ex.enter(PAIR, 1500)
        spot_order = next(o for o in result.orders if o.leg == "spot")
        assert spot_order.request.price == D("500.20")
        assert result.status == "open"


async def test_stalled_feed_pauses_trading() -> None:
    import asyncio

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from app.algo.engine import AlgoEngine
    from app.database import Base

    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    events: list[dict[str, object]] = []
    algo = AlgoEngine(async_sessionmaker(engine, expire_on_commit=False), {}, events.append)
    algo._feed_task = asyncio.create_task(asyncio.sleep(3600))
    now = asyncio.get_running_loop().time()

    algo._last_tick_mono = now - 2
    assert await algo._feed_healthy(now) is True

    algo._last_tick_mono = now - 30
    assert await algo._feed_healthy(now) is False
    assert algo.feed_stale
    assert algo._feed_task.cancelled()
    assert any("stalled" in str(e.get("message")) for e in events)
    await engine.dispose()


class _FakeWS:
    def __init__(self) -> None:
        self.sent: list[dict[str, object]] = []

    async def send(self, data: str) -> None:
        import json

        self.sent.append(json.loads(data))


class TestSharedFeed:
    def provider(self):  # type: ignore[no-untyped-def]
        from app.brokers.base import BrokerSession
        from app.market_data.angel_one import AngelOneMarketDataProvider

        p = AngelOneMarketDataProvider(
            "k", "c", BrokerSession(access_token="a", feed_token="f"), {"11": "NSE"}
        )
        p._ws = _FakeWS()  # type: ignore[assignment]
        return p

    async def test_side_subscription_uses_snap_mode_and_keeps_portfolio_mode(self) -> None:
        p = self.provider()
        await p.subscribe(["11"])
        await p.subscribe_side({"21": "NFO", "22": "NSE"}, 3, lambda _t: None)
        sent = p._ws.sent  # type: ignore[union-attr]
        assert sent[0]["params"]["mode"] == 2  # portfolio: quote
        side = sent[1]["params"]
        assert side["mode"] == 3
        assert {g["exchangeType"] for g in side["tokenList"]} == {1, 2}
        assert p._side_only == {"21", "22"}

    async def test_overlapping_token_upgraded_and_still_reaches_portfolio(self) -> None:
        p = self.provider()
        await p.subscribe(["11"])
        await p.subscribe_side({"11": "NSE"}, 3, lambda _t: None)
        actions = [(m["action"], m["params"]["mode"]) for m in p._ws.sent]  # type: ignore[union-attr]
        assert actions == [(1, 2), (0, 2), (1, 3)]
        assert "11" not in p._side_only

    async def test_reconnect_resubscribes_all_modes(self) -> None:
        p = self.provider()
        await p.subscribe(["11"])
        await p.subscribe_side({"21": "NFO"}, 3, lambda _t: None)
        p._ws = _FakeWS()  # type: ignore[assignment]
        p._subscribed.clear()
        await p._subscribe_modes(dict(p._token_modes))
        modes = {m["params"]["mode"] for m in p._ws.sent}  # type: ignore[union-attr]
        assert modes == {2, 3}
        assert p._subscribed == {"11", "21"}

    async def test_side_ticks_go_to_listener_not_portfolio_queue(self) -> None:
        import struct

        p = self.provider()
        got: list[str] = []
        await p.subscribe(["11"])
        await p.subscribe_side({"21": "NFO"}, 3, lambda t: got.append(t.instrument_token))

        def frame(token: str) -> bytes:
            f = bytearray(379)
            f[0], f[1] = 3, 2
            f[2 : 2 + len(token)] = token.encode()
            struct.pack_into("<q", f, 43, 50000)
            return bytes(f)

        class _Feed:
            def __init__(self, frames: list[bytes]) -> None:
                self.frames = frames

            def __aiter__(self):  # type: ignore[no-untyped-def]
                return self

            async def __anext__(self) -> bytes:
                if not self.frames:
                    raise StopAsyncIteration
                return self.frames.pop(0)

        p._ws = _Feed([frame("21"), frame("11")])  # type: ignore[assignment]
        await p._read_loop()
        assert got == ["21", "11"]
        queued = []
        while not p._queue.empty():
            item = p._queue.get_nowait()
            if item is not None:
                queued.append(item.instrument_token)
        assert queued == ["11"]

    async def test_engine_attaches_to_shared_feed(self) -> None:
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        from sqlalchemy.pool import StaticPool

        from app.algo.engine import AlgoEngine
        from app.database import Base

        db = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        async with db.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        p = self.provider()
        algo = AlgoEngine(
            async_sessionmaker(db, expire_on_commit=False), {}, lambda _m: None,
            shared_feed=lambda: p,
        )  # fmt: skip
        algo.pairs = [PAIR]
        await algo._attach_shared(p, {"1": "NSE", "2": "NFO"})
        assert algo.feed_connected
        assert algo.status()["feed_shared"] is True
        assert p._token_modes == {"1": 3, "2": 3}
        assert algo.apply_tick in p._listeners
        await db.dispose()
