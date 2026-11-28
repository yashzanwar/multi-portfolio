"""Live open-position state and unified delivery/intraday/F&O projection."""

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Account, BrokerInstrument, PositionRow, SecurityRow
from app.market_data.base import Tick
from app.portfolio import calculations as calc

_DELIVERY_PRODUCTS = {"CNC", "D", "DELIVERY"}


@dataclass(frozen=True)
class PositionAccount:
    account_id: str
    account_name: str
    broker: str
    quantity: Decimal
    average_price: Decimal
    invested_value: Decimal


@dataclass(frozen=True)
class PositionItem:
    id: str
    security_id: str
    position_type: str
    instrument_type: str
    symbol: str
    company_name: str | None
    exchange: str
    product: str
    quantity: Decimal
    average_price: Decimal
    ltp: Decimal | None
    invested_value: Decimal
    current_value: Decimal | None
    unrealized_pnl: Decimal | None
    realized_pnl: Decimal
    total_pnl: Decimal | None
    day_pnl: Decimal | None
    stale: bool
    accounts: tuple[PositionAccount, ...]
    prev_close: Decimal | None = None

    def with_market_update(
        self,
        *,
        ltp: Decimal,
        prev_close: Decimal | None,
        current_value: Decimal,
        unrealized_pnl: Decimal,
        day_pnl: Decimal | None,
    ) -> "PositionItem":
        return PositionItem(
            id=self.id,
            security_id=self.security_id,
            position_type=self.position_type,
            instrument_type=self.instrument_type,
            symbol=self.symbol,
            company_name=self.company_name,
            exchange=self.exchange,
            product=self.product,
            quantity=self.quantity,
            average_price=self.average_price,
            ltp=ltp,
            invested_value=self.invested_value,
            current_value=current_value,
            unrealized_pnl=unrealized_pnl,
            realized_pnl=self.realized_pnl,
            total_pnl=unrealized_pnl + self.realized_pnl,
            day_pnl=day_pnl,
            stale=False,
            accounts=self.accounts,
            prev_close=prev_close,
        )


@dataclass(frozen=True)
class PositionsSummary:
    positions_count: int
    unrealized_pnl: Decimal
    realized_pnl: Decimal
    total_pnl: Decimal
    day_pnl: Decimal
    unpriced_positions: int


@dataclass(frozen=True)
class PositionsView:
    items: tuple[PositionItem, ...]
    summary: PositionsSummary


class PositionBook:
    """In-memory PositionRow state updated by the same ticks as holdings."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._positions: dict[str, PositionItem] = {}
        self._token_map: dict[str, tuple[str, ...]] = {}
        self._lock = asyncio.Lock()

    @property
    def positions(self) -> list[PositionItem]:
        return list(self._positions.values())

    async def load(self) -> None:
        async with self._session_factory() as db:
            rows = (
                await db.execute(
                    select(PositionRow, SecurityRow, Account)
                    .join(SecurityRow, PositionRow.security_id == SecurityRow.id)
                    .join(Account, PositionRow.account_id == Account.id)
                    .where(PositionRow.quantity != Decimal("0"), Account.enabled.is_(True))
                )
            ).all()
            instruments = (
                await db.execute(
                    select(BrokerInstrument).where(
                        BrokerInstrument.broker == "angel_one",
                        BrokerInstrument.instrument_token.is_not(None),
                    )
                )
            ).scalars().all()

        positions = {
            row.id: _stored_position(row, security, account)
            for row, security, account in rows
        }
        position_ids_by_security: dict[str, list[str]] = {}
        for position in positions.values():
            position_ids_by_security.setdefault(position.security_id, []).append(position.id)
        token_map: dict[str, tuple[str, ...]] = {}
        for instrument in instruments:
            if instrument.instrument_token:
                ids = position_ids_by_security.get(instrument.security_id, [])
                if ids:
                    token_map[instrument.instrument_token] = tuple(ids)

        async with self._lock:
            self._positions = positions
            self._token_map = token_map

    async def apply_tick(self, tick: Tick) -> list[dict[str, object]]:
        async with self._lock:
            position_ids = self._token_map.get(tick.instrument_token, ())
            updates: list[dict[str, object]] = []
            for position_id in position_ids:
                old = self._positions.get(position_id)
                if old is None:
                    continue
                prev_close = tick.prev_close if tick.prev_close is not None else old.prev_close
                current = calc.current_value(old.quantity, tick.ltp)
                unrealized = calc.unrealized_pnl(current, old.invested_value)
                day = (
                    calc.day_pnl(old.quantity, tick.ltp, prev_close)
                    if prev_close is not None
                    else None
                )
                updated = old.with_market_update(
                    ltp=tick.ltp,
                    prev_close=prev_close,
                    current_value=current,
                    unrealized_pnl=unrealized,
                    day_pnl=day,
                )
                self._positions[position_id] = updated
                updates.append(_position_update_message(updated))
            return updates


def build_positions_view(
    positions: list[PositionItem],
    *,
    query: str | None = None,
    position_type: str | None = None,
    broker: str | None = None,
    account_id: str | None = None,
) -> PositionsView:
    delivery_items: list[PositionItem] = []
    if position_type in (None, "DELIVERY"):
        delivery_items.extend(
            position
            for position in positions
            if position.position_type == "DELIVERY"
            and _position_matches(
                position,
                position_type="DELIVERY",
                broker=broker,
                account_id=account_id,
            )
        )
        delivery_items = _merge_delivery_items(delivery_items)
    stored_items = [
        position
        for position in positions
        if position.position_type != "DELIVERY"
        if _position_matches(
            position,
            position_type=position_type,
            broker=broker,
            account_id=account_id,
        )
    ]
    items = delivery_items + stored_items

    if query:
        needle = query.casefold()
        items = [item for item in items if _matches_query(item, needle)]

    items.sort(key=lambda item: (item.position_type, item.symbol, item.id))
    return PositionsView(items=tuple(items), summary=_summarize(items))


def _position_matches(
    position: PositionItem,
    *,
    position_type: str | None,
    broker: str | None,
    account_id: str | None,
) -> bool:
    account = position.accounts[0]
    return (
        (position_type is None or position.position_type == position_type)
        and (broker is None or account.broker == broker)
        and (account_id is None or account.account_id == account_id)
    )


def _matches_query(item: PositionItem, needle: str) -> bool:
    return needle in item.symbol.casefold() or (
        item.company_name is not None and needle in item.company_name.casefold()
    )


def _stored_position(
    row: PositionRow, security: SecurityRow, account: Account
) -> PositionItem:
    invested = calc.invested_value(row.quantity, row.average_price)
    current = (
        calc.current_value(row.quantity, row.last_price)
        if row.last_price is not None
        else None
    )
    unrealized = calc.unrealized_pnl(current, invested) if current is not None else None
    day = (
        calc.day_pnl(row.quantity, row.last_price, row.prev_close)
        if row.last_price is not None and row.prev_close is not None
        else None
    )
    account_slice = PositionAccount(
        account_id=account.id,
        account_name=account.nickname,
        broker=account.broker,
        quantity=row.quantity,
        average_price=row.average_price,
        invested_value=invested,
    )
    if security.instrument_type != "EQUITY":
        position_type = "FNO"
    elif row.product.upper() in _DELIVERY_PRODUCTS:
        position_type = "DELIVERY"
    else:
        position_type = "INTRADAY"
    return PositionItem(
        id=row.id,
        security_id=security.id,
        position_type=position_type,
        instrument_type=security.instrument_type,
        symbol=security.tradingsymbol,
        company_name=security.company_name,
        exchange=security.exchange,
        product=row.product,
        quantity=row.quantity,
        average_price=row.average_price,
        ltp=row.last_price,
        invested_value=invested,
        current_value=current,
        unrealized_pnl=unrealized,
        realized_pnl=row.realized_pnl,
        total_pnl=unrealized + row.realized_pnl if unrealized is not None else None,
        day_pnl=day,
        stale=row.last_price is None,
        accounts=(account_slice,),
        prev_close=row.prev_close,
    )


def _merge_delivery_items(items: list[PositionItem]) -> list[PositionItem]:
    groups: dict[str, list[PositionItem]] = {}
    for item in items:
        groups.setdefault(item.symbol.casefold(), []).append(item)
    return [merged for group in groups.values() if (merged := _merge_delivery_group(group))]


def _merge_delivery_group(items: list[PositionItem]) -> PositionItem | None:
    accounts = _merge_delivery_accounts(items)
    quantity = sum((account.quantity for account in accounts), Decimal("0"))
    if quantity == 0:
        return None
    invested = sum((account.invested_value for account in accounts), Decimal("0"))
    current = _sum_optional(item.current_value for item in items)
    unrealized = calc.unrealized_pnl(current, invested) if current is not None else None
    realized = sum((item.realized_pnl for item in items), Decimal("0"))
    day = _sum_optional(item.day_pnl for item in items)
    representative = items[0]
    return PositionItem(
        id=f"delivery:{representative.symbol}",
        security_id=representative.security_id,
        position_type="DELIVERY",
        instrument_type="EQUITY",
        symbol=representative.symbol,
        company_name=representative.company_name,
        exchange=representative.exchange,
        product="DELIVERY",
        quantity=quantity,
        average_price=invested / quantity,
        ltp=next((item.ltp for item in items if item.ltp is not None), None),
        invested_value=invested,
        current_value=current,
        unrealized_pnl=unrealized,
        realized_pnl=realized,
        total_pnl=unrealized + realized if unrealized is not None else None,
        day_pnl=day,
        stale=any(item.stale for item in items),
        accounts=accounts,
        prev_close=next((item.prev_close for item in items if item.prev_close is not None), None),
    )


def _merge_delivery_accounts(items: list[PositionItem]) -> tuple[PositionAccount, ...]:
    grouped: dict[str, list[PositionAccount]] = {}
    for item in items:
        for account in item.accounts:
            grouped.setdefault(account.account_id, []).append(account)
    merged: list[PositionAccount] = []
    for slices in grouped.values():
        quantity = sum((account.quantity for account in slices), Decimal("0"))
        if quantity == 0:
            continue
        invested = sum((account.invested_value for account in slices), Decimal("0"))
        merged.append(
            PositionAccount(
                account_id=slices[0].account_id,
                account_name=slices[0].account_name,
                broker=slices[0].broker,
                quantity=quantity,
                average_price=invested / quantity,
                invested_value=invested,
            )
        )
    return tuple(merged)


def _sum_optional(values: Iterable[Decimal | None]) -> Decimal | None:
    collected = list(values)
    if any(value is None for value in collected):
        return None
    return sum((value for value in collected if value is not None), Decimal("0"))


def _summarize(items: list[PositionItem]) -> PositionsSummary:
    return PositionsSummary(
        positions_count=len(items),
        unrealized_pnl=sum(
            (item.unrealized_pnl for item in items if item.unrealized_pnl is not None),
            Decimal("0"),
        ),
        realized_pnl=sum((item.realized_pnl for item in items), Decimal("0")),
        total_pnl=sum(
            (item.total_pnl for item in items if item.total_pnl is not None), Decimal("0")
        ),
        day_pnl=sum((item.day_pnl for item in items if item.day_pnl is not None), Decimal("0")),
        unpriced_positions=sum(1 for item in items if item.total_pnl is None),
    )


def _position_update_message(position: PositionItem) -> dict[str, object]:
    return {
        "type": "position_price_update",
        "position_id": position.id,
        "security": position.symbol,
        "ltp": str(position.ltp),
        "unrealized_pnl": str(position.unrealized_pnl),
        "total_pnl": str(position.total_pnl),
        "day_pnl": str(position.day_pnl) if position.day_pnl is not None else None,
    }
