"""Valuation engine: in-memory portfolio state driven by market-data ticks.

On each tick, only the affected security is recomputed, then totals roll up.
Consumers receive a delta, never the whole portfolio. Falls back gracefully:
live tick -> REST LTP -> broker-reported last_price (marked stale).
"""

import asyncio
from collections.abc import Callable, Hashable, Mapping
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Account, HoldingRow, SecurityRow
from app.logging import get_logger
from app.market_data.base import MarketDataProvider, Tick
from app.portfolio import calculations as calc
from app.portfolio.consolidator import AccountMeta, consolidate, summarize
from app.portfolio.models import (
    BrokerName,
    ConsolidatedHolding,
    Exchange,
    InstrumentType,
    NormalizedHolding,
    PortfolioSummary,
    SecurityIdentity,
)

log = get_logger(__name__)


class ValuationEngine:
    """Holds the consolidated portfolio and applies live price updates."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        on_update: Callable[[dict[str, object]], None] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._on_update = on_update
        self._holdings: list[ConsolidatedHolding] = []
        # security identity key -> index in _holdings
        self._index: dict[Hashable, int] = {}
        # market-data token -> security identity key
        self._token_map: dict[str, Hashable] = {}
        self._summary: PortfolioSummary | None = None
        self._lock = asyncio.Lock()

    @property
    def summary(self) -> PortfolioSummary | None:
        return self._summary

    @property
    def holdings(self) -> list[ConsolidatedHolding]:
        return list(self._holdings)

    async def load(self) -> None:
        """(Re)build the consolidated portfolio from the database."""
        async with self._session_factory() as db:
            rows = (
                await db.execute(
                    select(HoldingRow, SecurityRow, Account)
                    .join(SecurityRow, HoldingRow.security_id == SecurityRow.id)
                    .join(Account, HoldingRow.account_id == Account.id)
                    .where(Account.enabled.is_(True))
                )
            ).all()

        normalized: list[NormalizedHolding] = []
        meta: dict[UUID, AccountMeta] = {}
        names: dict[SecurityIdentity, str] = {}
        for holding_row, security_row, account_row in rows:
            identity = SecurityIdentity(
                instrument_type=InstrumentType(security_row.instrument_type),
                isin=security_row.isin,
                exchange=Exchange(security_row.exchange),
                tradingsymbol=security_row.tradingsymbol,
                expiry=security_row.expiry,
                strike=security_row.strike,
                option_type=security_row.option_type,
            )
            account_uuid = UUID(account_row.id)
            normalized.append(
                NormalizedHolding(
                    account_id=account_uuid,
                    identity=identity,
                    quantity=holding_row.quantity,
                    average_cost=holding_row.average_cost,
                    last_price=holding_row.last_price,
                    prev_close=holding_row.prev_close,
                    as_of=holding_row.as_of,
                )
            )
            meta[account_uuid] = AccountMeta(
                name=account_row.nickname, broker=BrokerName(account_row.broker)
            )
            if security_row.company_name:
                names[identity] = security_row.company_name

        async with self._lock:
            self._holdings = consolidate(normalized, account_meta=meta, security_names=names)
            self._rebuild_index()
            self._summary = summarize(self._holdings)
        log.info("valuation.loaded", securities=len(self._holdings))

    async def apply_tick(self, tick: Tick) -> None:
        """Recompute one security from a live tick and publish a delta."""
        key = self._token_map.get(tick.instrument_token)
        if key is None:
            return
        async with self._lock:
            idx = self._index.get(key)
            if idx is None:
                return
            old = self._holdings[idx]
            value = calc.current_value(old.quantity, tick.ltp)
            pnl = calc.unrealized_pnl(value, old.invested_value)
            prev_close = tick.prev_close if tick.prev_close is not None else old.prev_close
            day = (
                calc.day_pnl(old.quantity, tick.ltp, prev_close)
                if prev_close is not None
                else None
            )
            updated = old.model_copy(
                update={
                    "ltp": tick.ltp,
                    "prev_close": prev_close,
                    "current_value": value,
                    "unrealized_pnl": pnl,
                    "pnl_percent": calc.pnl_percent(pnl, old.invested_value),
                    "day_pnl": day,
                    "stale": False,
                }
            )
            self._holdings[idx] = updated
            self._summary = summarize(self._holdings)
            summary = self._summary

        if self._on_update:
            self._on_update(
                {
                    "type": "price_update",
                    "security": updated.security.identity.tradingsymbol,
                    "ltp": str(tick.ltp),
                    "current_value": str(value),
                    "unrealized_pnl": str(pnl),
                    "pnl_percent": str(updated.pnl_percent)
                    if updated.pnl_percent is not None
                    else None,
                    "day_pnl": str(day) if day is not None else None,
                    "summary": {
                        "current_value": str(summary.current_value),
                        "invested_value": str(summary.invested_value),
                        "unrealized_pnl": str(summary.unrealized_pnl),
                        "pnl_percent": str(summary.pnl_percent)
                        if summary.pnl_percent is not None
                        else None,
                        "day_pnl": str(summary.day_pnl) if summary.day_pnl is not None else None,
                        "day_pnl_percent": str(summary.day_pnl_percent)
                        if summary.day_pnl_percent is not None
                        else None,
                        "updated_at": summary.updated_at.isoformat(),
                    },
                    "at": datetime.now(UTC).isoformat(),
                }
            )

    def map_token(self, token: str, identity: SecurityIdentity) -> None:
        from app.portfolio.consolidator import consolidation_key

        self._token_map[token] = consolidation_key(identity)

    def subscribed_tokens(self) -> list[str]:
        return list(self._token_map)

    def _rebuild_index(self) -> None:
        from app.portfolio.consolidator import consolidation_key

        self._index = {
            consolidation_key(h.security.identity): i for i, h in enumerate(self._holdings)
        }


async def resolve_prices_with_fallback(
    engine: ValuationEngine,
    provider: MarketDataProvider | None,
    token_to_identity: Mapping[str, SecurityIdentity],
) -> bool:
    """Price fallback chain: WS subscribe -> REST LTP -> keep broker last_price.

    Holdings keep their broker-reported last_price when every provider path
    fails, and the consolidator marks them stale rather than zeroing the total.
    """
    tokens = list(token_to_identity)
    if not tokens:
        return False
    for token, identity in token_to_identity.items():
        engine.map_token(token, identity)

    if provider is None:
        log.warning("valuation.no_provider", tokens=len(tokens))
        return False
    try:
        if not provider.connected:  # type: ignore[attr-defined]
            await provider.connect()
        await provider.subscribe(tokens)
        return True
    except Exception as exc:
        log.warning("valuation.ws_failed_falling_back_to_rest", detail=str(exc)[:200])
        try:
            quotes = await provider.get_ltp(tokens)
            now = datetime.now(UTC)
            for token, ltp in quotes.items():
                await engine.apply_tick(Tick(instrument_token=token, ltp=ltp, received_at=now))
        except Exception as rest_exc:
            log.warning("valuation.rest_failed_using_broker_prices", detail=str(rest_exc)[:200])
        return False
