"""Algo engine: live depth feed -> scanner -> risk -> two-leg execution.

One engine per app process. Runs a scan loop every `scan_interval_sec`
during NSE market hours, records quotes for backtesting, tracks virtual
"what-if" trades and manages open pair positions in paper or live mode.
"""

import asyncio
import contextlib
import json
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.algo.broker import AngelLiveBroker, ExecutionBroker, PaperBroker
from app.algo.config import AlgoConfig
from app.algo.costs import arb_round_trip_cost
from app.algo.executor import PairExecutor, PairResult
from app.algo.instruments import INSTRUMENT_MASTER_URL, build_pairs
from app.algo.market_events import MarketFlags, ban_list, corporate_actions
from app.algo.models import ArbPair, Opportunity, Quote
from app.algo.recorder import record
from app.algo.risk import RiskState, approve
from app.algo.strategy import OpenLegs, evaluate, exit_reason, mark_to_market
from app.brokers.angel_one import AngelOneBrokerAdapter
from app.brokers.base import BrokerAdapter, BrokerSession
from app.db.models import Account, AlgoEvent, AlgoOrder, AlgoSetting, AlgoTrade, AlgoWhatIf
from app.logging import get_logger
from app.market_data.angel_one import MODE_SNAP_QUOTE, AngelOneMarketDataProvider
from app.market_data.base import Tick
from app.services.account_service import decrypt_session, store_session

log = get_logger(__name__)
IST = ZoneInfo("Asia/Kolkata")
MARKET_OPEN = time(9, 15)
MARKET_CLOSE = time(15, 30)
FEED_START = time(9, 0)
FEED_RETRY_MIN_SEC = 60.0
FEED_RETRY_MAX_SEC = 600.0
CONNECTION_LIMIT_HINT = (
    "Angel One refused the connection (HTTP 429): too many websocket connections or "
    "attempts. Angel allows 3 per account and this app uses 2, so another backend or "
    "script (or connections left over from a restart) is still connected. "
)
OPEN_STATUSES = ("open", "exit_incomplete")
WHAT_IF_REASONS_OK = {"Too much capital"}


def now_ist() -> datetime:
    return datetime.now(IST).replace(tzinfo=None)


def is_market_open(at: datetime) -> bool:
    return at.weekday() < 5 and MARKET_OPEN <= at.time() <= MARKET_CLOSE


def _s(value: Decimal | None, places: int = 2) -> str | None:
    return None if value is None else str(round(value, places))


class AlgoEngine:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        account_adapters: Mapping[str, BrokerAdapter],
        broadcast: Callable[[dict[str, object]], None],
        proxy_url: str | None = None,
        shared_feed: Callable[[], object] | None = None,
    ) -> None:
        # Returns the portfolio's live Angel connection, if any. Reusing it keeps
        # the app at one websocket (Angel allows 3 per account).
        self._shared_feed = shared_feed or (lambda: None)
        self._shared: AngelOneMarketDataProvider | None = None
        self._side_tokens: set[str] = set()
        self._db = session_factory
        self._account_adapters = account_adapters
        self._broadcast = broadcast
        self._proxy_url = proxy_url
        self.cfg = AlgoConfig()
        self.pairs: list[ArbPair] = []
        self._pairs_by_key: dict[str, ArbPair] = {}
        self._pairs_date: date | None = None
        self.quotes: dict[str, Quote] = {}
        self.opportunities: list[Opportunity] = []
        self._feed: AngelOneMarketDataProvider | None = None
        self._feed_task: asyncio.Task[None] | None = None
        self._loop_task: asyncio.Task[None] | None = None
        self._paper = PaperBroker(self.quote_for)
        self._live: AngelLiveBroker | None = None
        self._trade_lock = asyncio.Lock()
        self._last_record = 0.0
        self._last_feed_attempt = 0.0
        self._feed_retry_sec = FEED_RETRY_MIN_SEC
        self._last_tick_mono = 0.0
        self.feed_stale = False
        self.feed_error: str | None = None
        # Unknown ban list blocks entries until NSE data is loaded.
        self.flags = MarketFlags(banned=None)
        self._flags_date: date | None = None
        self._ban_date: date | None = None
        self._last_flags_attempt = 0.0
        self.last_scan_at: datetime | None = None

    @property
    def db(self) -> async_sessionmaker[AsyncSession]:
        return self._db

    # ---------- lifecycle ----------

    async def start(self) -> None:
        self.cfg = await self._load_config()
        self._loop_task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._shared is not None:
            with contextlib.suppress(Exception):
                await self._shared.unsubscribe_side(list(self._side_tokens))
        for task in (self._loop_task, self._feed_task):
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        if self._feed:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._feed.close(), timeout=5)

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            try:
                at = now_ist()
                if at.weekday() < 5 and FEED_START <= at.time() <= MARKET_CLOSE:
                    await self._ensure_flags(at.date(), loop.time())
                    await self._ensure_feed(at, loop.time())
                if is_market_open(at) and await self._feed_healthy(loop.time()):
                    await self.scan(at)
                    if loop.time() - self._last_record >= self.cfg.record_interval_sec:
                        self._last_record = loop.time()
                        await record(at, self._recordable())
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.exception("algo.loop_error")
                await self.event("error", f"Engine loop error: {str(exc)[:200]}")
            await asyncio.sleep(self.cfg.scan_interval_sec)

    # ---------- NSE ban list & corporate actions ----------

    async def _ensure_flags(self, today: date, mono: float) -> None:
        if self._ban_date == today and self._flags_date == today:
            return
        if mono - self._last_flags_attempt < 300:
            return
        self._last_flags_attempt = mono
        if self._flags_date != today:
            try:
                actions = await corporate_actions(
                    today, today + timedelta(days=70), refresh_recent=True
                )
                self.flags = MarketFlags(banned=self.flags.banned, actions=actions)
                self._flags_date = today
            except Exception as exc:
                log.warning("algo.corporate_actions_failed", detail=str(exc)[:200])
        if self._ban_date != today:
            banned = await ban_list(today)
            if banned is not None:
                self.flags = MarketFlags(banned=banned, actions=self.flags.actions)
                self._ban_date = today
                await self.event(
                    "info",
                    f"F&O ban list loaded: {', '.join(sorted(banned)) or 'none'}",
                )
            else:
                self.flags = MarketFlags(banned=None, actions=self.flags.actions)

    # ---------- broker session & feed ----------

    async def _angel_account(self) -> tuple[Account, AngelOneBrokerAdapter] | None:
        async with self._db() as db:
            accounts = (
                await db.execute(
                    select(Account).where(Account.broker == "angel_one", Account.enabled)
                )
            ).scalars().all()
        for account in accounts:
            adapter = self._account_adapters.get(account.id)
            if isinstance(adapter, AngelOneBrokerAdapter):
                return account, adapter
        return None

    async def session(self) -> BrokerSession:
        found = await self._angel_account()
        if found is None:
            raise RuntimeError("No Angel One account connected.")
        account, adapter = found
        try:
            return decrypt_session(account)
        except Exception:
            session = await adapter.login()
            async with self._db() as db:
                row = await db.get(Account, account.id)
                if row is not None:
                    store_session(row, session)
                    await db.commit()
            return session

    def _current_shared(self) -> AngelOneMarketDataProvider | None:
        provider = self._shared_feed()
        return provider if isinstance(provider, AngelOneMarketDataProvider) else None

    def _feed_alive(self) -> bool:
        if self._shared is not None:
            return self._shared is self._current_shared() and self._shared.connected
        return self._feed_task is not None and not self._feed_task.done()

    async def _ensure_feed(self, at: datetime, mono: float) -> None:
        if self._feed_alive() and self._pairs_date == at.date():
            return
        if mono - self._last_feed_attempt < self._feed_retry_sec:
            return
        self._last_feed_attempt = mono
        found = await self._angel_account()
        if found is None:
            self.feed_error = "Connect an Angel One account to stream prices."
            return
        _, adapter = found
        try:
            session = await self.session()
            if self._pairs_date != at.date():
                await self._load_pairs(adapter, at.date())
            tokens = {p.spot_token: "NSE" for p in self.pairs}
            tokens.update({p.fut_token: "NFO" for p in self.pairs})
            shared = self._current_shared()
            if shared is not None and shared.connected:
                await self._attach_shared(shared, tokens)
                self._live = AngelLiveBroker(adapter, self.session)
                return
            self._shared = None
            if self._feed_task:
                self._feed_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await self._feed_task
            if self._feed:
                with contextlib.suppress(Exception):
                    await self._feed.close()
            self._feed = AngelOneMarketDataProvider(
                api_key=adapter.api_key,
                client_code=adapter.client_code,
                session=session,
                exchange_by_token=tokens,
                proxy_url=adapter.proxy_url,
                mode=MODE_SNAP_QUOTE,
            )
            await self._feed.connect()
            await self._feed.subscribe(list(tokens))
            self._last_tick_mono = asyncio.get_running_loop().time()
            self._feed_task = asyncio.create_task(self._consume(self._feed))
            self.feed_error = None
            self._feed_retry_sec = FEED_RETRY_MIN_SEC
            self._live = AngelLiveBroker(adapter, self.session)
            await self.event(
                "info", f"Depth feed connected (own connection): {len(self.pairs)} pairs"
            )
        except Exception as exc:
            if self._feed:
                with contextlib.suppress(Exception):
                    await self._feed.close()
            if "429" in str(exc):
                # Back off so retries don't keep Angel's limit tripped.
                self._feed_retry_sec = min(self._feed_retry_sec * 2, FEED_RETRY_MAX_SEC)
                self.feed_error = (
                    f"{CONNECTION_LIMIT_HINT}Retrying in {self._feed_retry_sec / 60:.0f} min."
                )
            else:
                self._feed_retry_sec = FEED_RETRY_MIN_SEC
                self.feed_error = str(exc)[:200]
            log.warning("algo.feed_failed", detail=str(exc)[:200], retry_sec=self._feed_retry_sec)

    async def _attach_shared(
        self, shared: AngelOneMarketDataProvider, tokens: dict[str, str]
    ) -> None:
        """Stream depth over the portfolio's existing connection."""
        # Drop our own connection if we had fallen back to one.
        if self._feed_task:
            self._feed_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._feed_task
            self._feed_task = None
        if self._feed:
            with contextlib.suppress(Exception):
                await self._feed.close()
            self._feed = None
        stale = [t for t in self._side_tokens if t not in tokens]
        if stale and self._shared is shared:
            await shared.unsubscribe_side(stale)
        await shared.subscribe_side(tokens, MODE_SNAP_QUOTE, self.apply_tick)
        self._shared = shared
        self._side_tokens = set(tokens)
        self._last_tick_mono = asyncio.get_running_loop().time()
        self.feed_error = None
        self._feed_retry_sec = FEED_RETRY_MIN_SEC
        await self.event(
            "info", f"Depth feed connected (shared connection): {len(self.pairs)} pairs"
        )

    def request_feed_retry(self) -> None:
        """Manual reconnect: skip any backoff on the next loop."""
        self._feed_retry_sec = FEED_RETRY_MIN_SEC
        self._last_feed_attempt = 0.0

    async def _feed_healthy(self, mono: float) -> bool:
        """A silently stalled websocket leaves every quote looking valid but stale.
        If no tick at all arrives for `feed_stale_sec`, stop trading and reconnect."""
        if not self._feed_alive():
            return False
        silent = mono - self._last_tick_mono
        if silent <= self.cfg.feed_stale_sec:
            if self.feed_stale:
                self.feed_stale = False
                await self.event("info", "Depth feed recovered.")
            return True
        if not self.feed_stale:
            self.feed_stale = True
            await self.event(
                "warning",
                f"No ticks for {silent:.0f}s: feed looks stalled. Trading paused, reconnecting.",
            )
        if self._shared is not None:
            # Closing ends the portfolio stream; its reconnect loop re-subscribes
            # every token (including ours) on the new connection.
            with contextlib.suppress(Exception):
                await self._shared.close()
        elif self._feed_task is not None:
            self._feed_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._feed_task
        self._last_tick_mono = mono
        self._last_feed_attempt = 0.0  # retry immediately
        return False

    async def _load_pairs(self, adapter: AngelOneBrokerAdapter, today: date) -> None:
        async with adapter.create_client() as client:
            resp = await client.get(INSTRUMENT_MASTER_URL, timeout=120)
        resp.raise_for_status()
        self.pairs = build_pairs(resp.json(), today)
        self._pairs_by_key = {p.key: p for p in self.pairs}
        self._pairs_date = today
        log.info("algo.pairs_loaded", pairs=len(self.pairs))

    async def _consume(self, feed: AngelOneMarketDataProvider) -> None:
        async for tick in feed.stream():
            self.apply_tick(tick)

    def apply_tick(self, tick: Tick) -> None:
        with contextlib.suppress(RuntimeError):
            self._last_tick_mono = asyncio.get_running_loop().time()
        if tick.best_bid is None or tick.best_ask is None:
            return
        self.quotes[tick.instrument_token] = Quote(
            bid=tick.best_bid,
            ask=tick.best_ask,
            bid_qty=tick.bid_qty or 0,
            ask_qty=tick.ask_qty or 0,
            ltp=tick.ltp,
            at=tick.received_at,
            bids=tick.bid_levels,
            asks=tick.ask_levels,
        )

    def quote_for(self, token: str) -> Quote | None:
        return self.quotes.get(token)

    @property
    def feed_connected(self) -> bool:
        if self._shared is not None:
            return self._feed_alive()
        return bool(self._feed and self._feed.connected)

    def _recordable(self) -> list[tuple[ArbPair, Quote, Quote]]:
        rows = []
        for pair in self.pairs:
            spot, fut = self.quotes.get(pair.spot_token), self.quotes.get(pair.fut_token)
            if spot and fut:
                rows.append((pair, spot, fut))
        return rows

    # ---------- scanning ----------

    async def scan(self, at: datetime) -> None:
        cfg = self.cfg
        rows = self._recordable()
        self.opportunities = sorted(
            (
                evaluate(pair, spot, fut, at.date(), cfg, flags=self.flags)
                for pair, spot, fut in rows
            ),
            key=lambda o: o.annual_return_pct,
            reverse=True,
        )
        self.last_scan_at = at
        await self._update_what_ifs(at)
        async with self._trade_lock:
            await self._manage_exits(at)
            if cfg.entry_start <= at.time() <= cfg.entry_end:
                await self._enter(at)
        self._broadcast({"type": "algo_scanner", **self.scanner_payload()})

    def scanner_payload(self) -> dict[str, Any]:
        return {
            "updated_at": self.last_scan_at.isoformat() if self.last_scan_at else None,
            "feed_connected": self.feed_connected,
            "rows": [self.opportunity_row(o) for o in self.opportunities],
        }

    @staticmethod
    def opportunity_row(o: Opportunity) -> dict[str, Any]:
        return {
            "key": o.pair.key,
            "symbol": o.pair.symbol,
            "expiry": o.pair.expiry.isoformat(),
            "lot_size": o.pair.lot_size,
            "spot_bid": _s(o.spot.bid),
            "spot_ask": _s(o.spot.ask),
            "fut_bid": _s(o.fut.bid),
            "fut_ask": _s(o.fut.ask),
            "basis": _s(o.basis),
            "basis_pct": _s(o.basis_pct, 3),
            "fair_fut": _s(o.fair_fut),
            "excess": _s(o.excess),
            "days_to_expiry": o.days_to_expiry,
            "gross_pnl": _s(o.gross_pnl),
            "costs": _s(o.costs),
            "net_pnl": _s(o.net_pnl),
            "capital_required": _s(o.capital_required),
            "annual_return_pct": _s(o.annual_return_pct),
            "tradable": o.tradable,
            "reasons": o.reasons,
        }

    # ---------- what-if tracker ----------

    async def _update_what_ifs(self, at: datetime) -> None:
        cfg_no_kill = self.cfg.model_copy(update={"kill_switch": False})
        async with self._db() as db:
            open_rows = (
                await db.execute(select(AlgoWhatIf).where(AlgoWhatIf.status == "open"))
            ).scalars().all()
            tracked = {row.pair_key for row in open_rows}
            for row in open_rows:
                pair = self._pairs_by_key.get(row.pair_key)
                spot = self.quotes.get(pair.spot_token) if pair else None
                fut = self.quotes.get(pair.fut_token) if pair else None
                if spot is None or fut is None:
                    continue
                legs = OpenLegs(row.expiry, row.qty, row.spot_entry, row.fut_entry)
                costs = arb_round_trip_cost(
                    qty=row.qty,
                    spot_entry=row.spot_entry,
                    fut_entry=row.fut_entry,
                    spot_exit=spot.bid,
                    fut_exit=fut.ask,
                    on=at.date(),
                )
                pnl = mark_to_market(legs, spot, fut) - costs
                held = max((at - _ist_naive(row.opened_at)).days, 1)
                row.current_pnl = round(pnl, 2)
                row.current_annual_pct = round(
                    pnl / row.capital_required * 100 * 365 / held, 2
                )
                reason = exit_reason(legs, spot, fut, at, cfg_no_kill)
                if reason:
                    row.status = "closed"
                    row.exit_reason = reason
                    row.closed_at = datetime.now(UTC)
            for opp in self.opportunities:
                if opp.pair.key in tracked or not _what_if_eligible(opp, self.cfg):
                    continue
                db.add(
                    AlgoWhatIf(
                        pair_key=opp.pair.key,
                        symbol=opp.pair.symbol,
                        expiry=opp.pair.expiry,
                        qty=opp.qty,
                        spot_entry=opp.spot.buy_price(opp.qty),
                        fut_entry=opp.fut.sell_price(opp.qty),
                        capital_required=round(opp.capital_required, 2),
                        expected_annual_pct=round(opp.annual_return_pct, 2),
                    )
                )
            await db.commit()

    # ---------- trading ----------

    def _broker(self) -> ExecutionBroker:
        if self.cfg.mode == "live":
            if self._live is None:
                raise RuntimeError("Live broker not ready (Angel One feed not connected).")
            return self._live
        return self._paper

    async def _risk_state(self, db: AsyncSession, at: datetime) -> RiskState:
        trades = (
            await db.execute(select(AlgoTrade).where(AlgoTrade.mode == self.cfg.mode))
        ).scalars().all()
        open_trades = [t for t in trades if t.status in OPEN_STATUSES]
        today = at.date()
        day_pnl = sum(
            (
                t.realized_pnl or Decimal("0")
                for t in trades
                if t.closed_at and _ist_naive(t.closed_at).date() == today
            ),
            Decimal("0"),
        )
        cash = None
        if self.cfg.mode == "live" and self._live is not None:
            with contextlib.suppress(Exception):
                cash = await self._live.available_cash()
        return RiskState(
            open_trades=len(open_trades),
            capital_in_use=sum((t.capital_required for t in open_trades), Decimal("0")),
            day_realized_pnl=day_pnl,
            open_symbols=frozenset(t.symbol for t in open_trades),
            broker_available_cash=cash,
        )

    async def _enter(self, at: datetime) -> None:
        cfg = self.cfg
        if not cfg.enabled or cfg.kill_switch:
            return
        for opp in self.opportunities:
            if not opp.tradable:
                continue
            async with self._db() as db:
                state = await self._risk_state(db, at)
            decision = approve(opp, state, cfg)
            if not decision.approved:
                continue
            executor = PairExecutor(self._broker(), self.quote_for, cfg)
            await self.event(
                "info",
                f"Entering {opp.pair.symbol} {opp.pair.expiry:%d-%b}: "
                f"{opp.annual_return_pct:.2f}% a year expected ({cfg.mode})",
            )
            result = await executor.enter(opp.pair, opp.qty)
            await self._record_entry(opp, result)

    async def _record_entry(self, opp: Opportunity, result: PairResult) -> None:
        cfg = self.cfg
        async with self._db() as db:
            trade = AlgoTrade(
                mode=cfg.mode,
                status=result.status,
                symbol=opp.pair.symbol,
                expiry=opp.pair.expiry,
                lot_size=opp.pair.lot_size,
                qty=result.qty,
                spot_token=opp.pair.spot_token,
                spot_symbol=opp.pair.spot_symbol,
                fut_token=opp.pair.fut_token,
                fut_symbol=opp.pair.fut_symbol,
                tick_size=opp.pair.tick_size,
                spot_entry=result.spot.avg_price,
                fut_entry=result.fut.avg_price,
                capital_required=round(opp.capital_required, 2),
                expected_annual_pct=round(opp.annual_return_pct, 2),
                expected_net_pnl=round(opp.net_pnl, 2),
                message=result.message or None,
            )
            if result.status in ("skipped", "unwound"):
                trade.closed_at = datetime.now(UTC)
                if result.unwind and result.unwind.filled_qty:
                    trade.realized_pnl = round(
                        (result.fut.avg_price - result.unwind.avg_price)
                        * result.unwind.filled_qty,
                        2,
                    )
            db.add(trade)
            await db.flush()
            self._add_orders(db, trade.id, result)
            await db.commit()
            for row in (
                await db.execute(
                    select(AlgoWhatIf).where(
                        AlgoWhatIf.pair_key == opp.pair.key, AlgoWhatIf.status == "open"
                    )
                )
            ).scalars():
                row.traded = result.status == "open"
            await db.commit()
        level = "info" if result.status == "open" else "warning"
        await self.event(
            level, f"{opp.pair.symbol}: entry {result.status}. {result.message}".strip()
        )

    def _add_orders(self, db: AsyncSession, trade_id: str, result: PairResult) -> None:
        for rec in result.orders:
            db.add(
                AlgoOrder(
                    trade_id=trade_id,
                    mode=self.cfg.mode,
                    purpose=rec.purpose,
                    leg=rec.leg,
                    broker_order_id=rec.order_id,
                    tradingsymbol=rec.request.tradingsymbol,
                    side=rec.request.side.value,
                    qty=rec.request.qty,
                    limit_price=rec.request.price,
                    status=rec.status.state,
                    filled_qty=rec.status.filled_qty,
                    avg_price=rec.status.avg_price,
                    message=rec.status.message or None,
                )
            )

    async def _manage_exits(self, at: datetime, *, force_ids: set[str] | None = None) -> None:
        async with self._db() as db:
            trades = (
                await db.execute(
                    select(AlgoTrade).where(
                        AlgoTrade.mode == self.cfg.mode, AlgoTrade.status.in_(OPEN_STATUSES)
                    )
                )
            ).scalars().all()
        for trade in trades:
            pair = _pair_from_trade(trade)
            spot, fut = self.quotes.get(pair.spot_token), self.quotes.get(pair.fut_token)
            if spot is None or fut is None:
                continue
            legs = OpenLegs(trade.expiry, trade.qty, trade.spot_entry, trade.fut_entry)
            reason = "manual" if force_ids and trade.id in force_ids else None
            reason = reason or exit_reason(legs, spot, fut, at, self.cfg)
            if reason is None:
                continue
            executor = PairExecutor(self._broker(), self.quote_for, self.cfg)
            result = await executor.exit(pair, trade.qty)
            await self._record_exit(trade.id, reason, result, at)

    async def _record_exit(
        self, trade_id: str, reason: str, result: PairResult, at: datetime
    ) -> None:
        async with self._db() as db:
            trade = await db.get(AlgoTrade, trade_id)
            if trade is None:
                return
            self._add_orders(db, trade.id, result)
            if result.status == "closed":
                spot_exit, fut_exit = result.spot.avg_price, result.fut.avg_price
                costs = arb_round_trip_cost(
                    qty=trade.qty,
                    spot_entry=trade.spot_entry,
                    fut_entry=trade.fut_entry,
                    spot_exit=spot_exit,
                    fut_exit=fut_exit,
                    on=at.date(),
                )
                gross = (spot_exit - trade.spot_entry) * trade.qty + (
                    trade.fut_entry - fut_exit
                ) * trade.qty
                trade.status = "closed"
                trade.spot_exit = spot_exit
                trade.fut_exit = fut_exit
                trade.costs = round(costs, 2)
                trade.realized_pnl = round(gross - costs, 2)
                trade.exit_reason = reason
                trade.closed_at = datetime.now(UTC)
                msg = f"{trade.symbol}: closed ({reason}), P&L ₹{trade.realized_pnl}"
                level = "info"
            else:
                trade.status = "exit_incomplete"
                trade.message = result.message
                msg = f"{trade.symbol}: EXIT INCOMPLETE ({reason}). {result.message}"
                level = "error"
            await db.commit()
        await self.event(level, msg)

    async def close_trade(self, trade_id: str) -> None:
        async with self._trade_lock:
            await self._manage_exits(now_ist(), force_ids={trade_id})

    # ---------- config & events ----------

    async def _load_config(self) -> AlgoConfig:
        async with self._db() as db:
            row = await db.get(AlgoSetting, "config")
        if row is None:
            return AlgoConfig()
        return AlgoConfig.model_validate_json(row.value)

    async def save_config(self, cfg: AlgoConfig) -> None:
        async with self._db() as db:
            row = await db.get(AlgoSetting, "config")
            if row is None:
                db.add(AlgoSetting(key="config", value=cfg.model_dump_json()))
            else:
                row.value = cfg.model_dump_json()
            await db.commit()
        changes = {
            k: v
            for k, v in cfg.model_dump(mode="json").items()
            if self.cfg.model_dump(mode="json").get(k) != v
        }
        self.cfg = cfg
        if changes:
            await self.event("info", f"Settings changed: {json.dumps(changes)[:300]}")
        self._broadcast({"type": "algo_status", **self.status()})

    async def event(self, level: str, message: str) -> None:
        log.info("algo.event", level=level, message=message)
        async with self._db() as db:
            db.add(AlgoEvent(level=level, message=message))
            await db.commit()
        self._broadcast(
            {
                "type": "algo_event",
                "level": level,
                "message": message,
                "created_at": datetime.now(UTC).isoformat(),
            }
        )

    def status(self) -> dict[str, Any]:
        at = now_ist()
        return {
            "mode": self.cfg.mode,
            "enabled": self.cfg.enabled,
            "kill_switch": self.cfg.kill_switch,
            "market_open": is_market_open(at),
            "feed_connected": self.feed_connected,
            "feed_stale": self.feed_stale,
            "feed_shared": self._shared is not None,
            "feed_error": self.feed_error,
            "pairs": len(self.pairs),
            "quotes": len(self.quotes),
            "last_scan_at": self.last_scan_at.isoformat() if self.last_scan_at else None,
            "live_ready": self._live is not None,
            "ban_list": sorted(self.flags.banned) if self.flags.banned is not None else None,
            "corporate_actions_loaded": self._flags_date is not None,
        }


def _what_if_eligible(opp: Opportunity, cfg: AlgoConfig) -> bool:
    return (
        opp.annual_return_pct >= cfg.min_annual_return_pct
        and set(opp.reasons) <= WHAT_IF_REASONS_OK
    )


def _pair_from_trade(trade: AlgoTrade) -> ArbPair:
    return ArbPair(
        symbol=trade.symbol,
        expiry=trade.expiry,
        lot_size=trade.lot_size,
        spot_token=trade.spot_token,
        spot_symbol=trade.spot_symbol,
        fut_token=trade.fut_token,
        fut_symbol=trade.fut_symbol,
        tick_size=trade.tick_size,
    )


def _ist_naive(value: datetime) -> datetime:
    aware = value if value.tzinfo else value.replace(tzinfo=UTC)
    return aware.astimezone(IST).replace(tzinfo=None)
