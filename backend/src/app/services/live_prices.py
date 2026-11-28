"""Lifecycle for streaming Angel One prices into the portfolio valuation."""

import asyncio
import contextlib
import re
from collections.abc import Callable, Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.brokers.angel_one import AngelOneBrokerAdapter
from app.brokers.base import BrokerSession
from app.db.models import BrokerInstrument, HoldingRow, PositionRow, SecurityRow
from app.logging import get_logger
from app.market_data.angel_one import EXCHANGE_TYPES, AngelOneMarketDataProvider
from app.market_data.base import MarketDataProvider
from app.portfolio.models import Exchange, InstrumentType, SecurityIdentity
from app.services.positions import PositionBook
from app.services.valuation import ValuationEngine, resolve_prices_with_fallback

log = get_logger(__name__)
INSTRUMENT_MASTER_URL = (
    "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
)
_master_lookup: dict[tuple[str, str], tuple[str, str]] | None = None
_derivative_lookup: "DerivativeIndex | None" = None

# Exchange-style F&O symbols (used by Groww/Zerodha) vs Angel's DDMMMYY style:
#   MUTHOOTFIN27JANFUT (YY MMM FUT), NIFTY27JAN25000CE (monthly option),
#   NIFTY2711325000CE (weekly option: YY, month 1-9/O/N/D, DD).
_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
_WEEKLY_MONTH = {**{str(i): i for i in range(1, 10)}, "O": 10, "N": 11, "D": 12}
_MONTH_RE = "|".join(_MONTHS)
_FUTURE_RE = re.compile(rf"^(?P<name>[A-Z0-9&-]+?)(?P<yy>\d{{2}})(?P<mon>{_MONTH_RE})FUT$")
_MONTHLY_OPTION_RE = re.compile(
    rf"^(?P<name>[A-Z0-9&-]+?)(?P<yy>\d{{2}})(?P<mon>{_MONTH_RE})"
    r"(?P<strike>\d+(?:\.\d+)?)(?P<kind>CE|PE)$"
)
_WEEKLY_OPTION_RE = re.compile(
    r"^(?P<name>[A-Z0-9&-]+?)(?P<yy>\d{2})(?P<m>[1-9OND])(?P<dd>\d{2})"
    r"(?P<strike>\d+(?:\.\d+)?)(?P<kind>CE|PE)$"
)

# (exchange, underlying name, "FUT"|"CE"|"PE", strike or None) -> [(expiry, token, symbol)]
DerivativeIndex = dict[tuple[str, str, str, Decimal | None], list[tuple[date, str, str]]]


async def start_angel_live_prices(
    session_factory: async_sessionmaker[AsyncSession],
    valuation: ValuationEngine,
    positions: PositionBook,
    adapter: AngelOneBrokerAdapter,
    session: BrokerSession,
    on_status: Callable[[bool], None] | None = None,
    on_update: Callable[[dict[str, object]], None] | None = None,
) -> tuple[MarketDataProvider, asyncio.Task[None] | None]:
    await _resolve_missing_angel_instruments(session_factory, adapter)
    await positions.load()
    token_to_identity, exchange_by_token = await _angel_instruments(session_factory)
    provider = AngelOneMarketDataProvider(
        api_key=adapter.api_key,
        client_code=adapter.client_code,
        session=session,
        exchange_by_token=exchange_by_token,
        proxy_url=adapter.proxy_url,
    )
    streaming = await resolve_prices_with_fallback(valuation, provider, token_to_identity)
    if not token_to_identity:
        if on_status:
            on_status(False)
        return provider, None
    if on_status:
        on_status(streaming)
    task = asyncio.create_task(
        _consume(
            provider,
            valuation,
            positions,
            on_status,
            on_update,
            tokens=token_to_identity,
            initially_connected=streaming,
        )
    )
    log.info("market_data.streaming", provider="angel_one", tokens=len(token_to_identity))
    return provider, task


async def stop_live_prices(
    provider: MarketDataProvider | None, task: asyncio.Task[None] | None
) -> None:
    if task:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    if provider:
        try:
            await asyncio.wait_for(provider.close(), timeout=5)
        except TimeoutError:
            log.warning("market_data.close_timeout")


async def _consume(
    provider: MarketDataProvider,
    valuation: ValuationEngine,
    positions: PositionBook,
    on_status: Callable[[bool], None] | None,
    on_update: Callable[[dict[str, object]], None] | None,
    *,
    tokens: Iterable[str],
    initial_retry_delay: float = 1,
    initially_connected: bool = True,
) -> None:
    subscribed_tokens = list(tokens)
    try:
        if not initially_connected:
            await _reconnect(
                provider,
                subscribed_tokens,
                on_status,
                initial_retry_delay=initial_retry_delay,
            )
        while True:
            try:
                await _forward_ticks(provider, valuation, positions, on_update)
            except Exception as exc:
                log.warning("market_data.stream_stopped", detail=str(exc)[:200])
            if on_status:
                on_status(False)
            with contextlib.suppress(Exception):
                await provider.close()
            await _reconnect(
                provider,
                subscribed_tokens,
                on_status,
                initial_retry_delay=initial_retry_delay,
            )
    except asyncio.CancelledError:
        if on_status:
            on_status(False)
        raise


async def _forward_ticks(
    provider: MarketDataProvider,
    valuation: ValuationEngine,
    positions: PositionBook,
    on_update: Callable[[dict[str, object]], None] | None,
) -> None:
    async for tick in provider.stream():
        await valuation.apply_tick(tick)
        if on_update:
            for update in await positions.apply_tick(tick):
                on_update(update)
        else:
            await positions.apply_tick(tick)
    raise ConnectionError("market data stream ended")


async def _reconnect(
    provider: MarketDataProvider,
    tokens: list[str],
    on_status: Callable[[bool], None] | None,
    *,
    initial_retry_delay: float,
) -> None:
    retry_delay = initial_retry_delay
    while True:
        await asyncio.sleep(retry_delay)
        try:
            await provider.connect()
            await provider.subscribe(tokens)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("market_data.reconnect_failed", detail=str(exc)[:200])
            with contextlib.suppress(Exception):
                await provider.close()
            retry_delay = min(max(retry_delay * 2, 1), 30)
            continue
        if on_status:
            on_status(True)
        log.info("market_data.reconnected", tokens=len(tokens))
        return


async def _angel_instruments(
    session_factory: async_sessionmaker[AsyncSession],
) -> tuple[dict[str, SecurityIdentity], dict[str, str]]:
    portfolio_security_ids = select(HoldingRow.security_id).union(select(PositionRow.security_id))
    async with session_factory() as db:
        rows = (
            await db.execute(
                select(BrokerInstrument, SecurityRow)
                .join(SecurityRow, BrokerInstrument.security_id == SecurityRow.id)
                .where(
                    BrokerInstrument.broker == "angel_one",
                    BrokerInstrument.instrument_token.is_not(None),
                    SecurityRow.id.in_(portfolio_security_ids),
                )
            )
        ).all()

    identities: dict[str, SecurityIdentity] = {}
    exchanges: dict[str, str] = {}
    for instrument, security in rows:
        token = instrument.instrument_token
        if not token:
            continue
        identities[token] = SecurityIdentity(
            instrument_type=InstrumentType(security.instrument_type),
            isin=security.isin,
            exchange=Exchange(security.exchange),
            tradingsymbol=security.tradingsymbol,
            expiry=security.expiry,
            strike=security.strike,
            option_type=security.option_type,
        )
        exchanges[token] = security.exchange
    return identities, exchanges


async def _resolve_missing_angel_instruments(
    session_factory: async_sessionmaker[AsyncSession], adapter: AngelOneBrokerAdapter
) -> int:
    portfolio_security_ids = select(HoldingRow.security_id).union(select(PositionRow.security_id))
    async with session_factory() as db:
        securities = (
            await db.execute(select(SecurityRow).where(SecurityRow.id.in_(portfolio_security_ids)))
        ).scalars().all()
        mapped_ids = set(
            (
                await db.execute(
                    select(BrokerInstrument.security_id).where(
                        BrokerInstrument.broker == "angel_one",
                        BrokerInstrument.instrument_token.is_not(None),
                    )
                )
            ).scalars()
        )
    missing = [security for security in securities if security.id not in mapped_ids]
    if not missing:
        return 0

    lookup = await _load_instrument_master(adapter)
    derivatives = _derivative_lookup or {}
    resolved = [
        (security, match)
        for security in missing
        if (
            match := lookup.get((security.exchange, security.tradingsymbol))
            or match_exchange_style_derivative(
                derivatives, security.exchange, security.tradingsymbol
            )
        )
    ]
    async with session_factory() as db:
        for security, (token, broker_symbol) in resolved:
            existing = (
                await db.execute(
                    select(BrokerInstrument).where(
                        BrokerInstrument.broker == "angel_one",
                        BrokerInstrument.broker_symbol == broker_symbol,
                        BrokerInstrument.exchange == security.exchange,
                    )
                )
            ).scalar_one_or_none()
            if existing:
                existing.security_id = security.id
                existing.instrument_token = token
            else:
                db.add(
                    BrokerInstrument(
                        broker="angel_one",
                        broker_symbol=broker_symbol,
                        exchange=security.exchange,
                        instrument_token=token,
                        security_id=security.id,
                    )
                )
        await db.commit()
    log.info(
        "market_data.instruments_resolved",
        resolved=len(resolved),
        unresolved=len(missing) - len(resolved),
    )
    return len(resolved)


async def _load_instrument_master(
    adapter: AngelOneBrokerAdapter,
) -> Mapping[tuple[str, str], tuple[str, str]]:
    global _master_lookup, _derivative_lookup
    if _master_lookup is not None:
        return _master_lookup
    async with adapter.create_client() as client:
        response = await client.get(INSTRUMENT_MASTER_URL, timeout=60)
    response.raise_for_status()
    rows = response.json()
    _master_lookup = _index_instrument_master(rows)
    _derivative_lookup = index_derivatives(rows)
    return _master_lookup


def _index_instrument_master(
    rows: Iterable[Mapping[str, Any]],
) -> dict[tuple[str, str], tuple[str, str]]:
    lookup: dict[tuple[str, str], tuple[str, str]] = {}
    duplicates: set[tuple[str, str]] = set()
    for row in rows:
        exchange = str(row.get("exch_seg", ""))
        broker_symbol = str(row.get("symbol", ""))
        token = str(row.get("token", ""))
        if exchange not in EXCHANGE_TYPES or not broker_symbol or not token:
            continue
        key = (exchange, broker_symbol.removesuffix("-EQ"))
        if key in lookup:
            duplicates.add(key)
        else:
            lookup[key] = (token, broker_symbol)
    for key in duplicates:
        lookup.pop(key, None)
    return lookup

def index_derivatives(rows: Iterable[Mapping[str, Any]]) -> DerivativeIndex:
    index: DerivativeIndex = {}
    for row in rows:
        exchange = str(row.get("exch_seg", ""))
        instrument_type = str(row.get("instrumenttype", ""))
        symbol = str(row.get("symbol", ""))
        token = str(row.get("token", ""))
        if exchange not in ("NFO", "BFO") or not symbol or not token:
            continue
        try:
            expiry = datetime.strptime(str(row.get("expiry", "")), "%d%b%Y").date()
        except ValueError:
            continue
        name = str(row.get("name", ""))
        key: tuple[str, str, str, Decimal | None]
        if instrument_type.startswith("FUT"):
            key = (exchange, name, "FUT", None)
        elif instrument_type.startswith("OPT") and symbol[-2:] in ("CE", "PE"):
            try:
                strike = (Decimal(str(row.get("strike"))) / 100).normalize()
            except InvalidOperation:
                continue
            key = (exchange, name, symbol[-2:], strike)
        else:
            continue
        index.setdefault(key, []).append((expiry, token, symbol))
    return index


def match_exchange_style_derivative(
    index: DerivativeIndex, exchange: str, tradingsymbol: str
) -> tuple[str, str] | None:
    """Find the Angel (token, symbol) for an exchange-style F&O symbol."""
    if exchange not in ("NFO", "BFO"):
        return None
    if m := _FUTURE_RE.match(tradingsymbol):
        return _in_month(index.get((exchange, m["name"], "FUT", None)), m["yy"], m["mon"])
    if m := _WEEKLY_OPTION_RE.match(tradingsymbol):
        try:
            expiry = date(2000 + int(m["yy"]), _WEEKLY_MONTH[m["m"]], int(m["dd"]))
        except ValueError:
            expiry = None
        if expiry is not None:
            key = (exchange, m["name"], m["kind"], Decimal(m["strike"]).normalize())
            for candidate_expiry, token, symbol in index.get(key, []):
                if candidate_expiry == expiry:
                    return token, symbol
    if m := _MONTHLY_OPTION_RE.match(tradingsymbol):
        key = (exchange, m["name"], m["kind"], Decimal(m["strike"]).normalize())
        return _in_month(index.get(key), m["yy"], m["mon"])
    return None


def _in_month(
    candidates: list[tuple[date, str, str]] | None, yy: str, month: str
) -> tuple[str, str] | None:
    year, month_number = 2000 + int(yy), _MONTHS.index(month) + 1
    in_month = [
        c for c in candidates or [] if (c[0].year, c[0].month) == (year, month_number)
    ]
    if not in_month:
        return None
    # Monthly contracts expire on the last expiry of the month.
    _, token, symbol = max(in_month)
    return token, symbol
