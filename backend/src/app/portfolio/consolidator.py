"""Portfolio consolidation: group per-account holdings into canonical securities.

Guarantees:
- Same ISIN across accounts/exchanges consolidates into one security.
- Quantity and cost basis aggregate from actual lots, never averaged averages.
- A missing LTP degrades the row to stale (valued at cost) instead of
  poisoning the portfolio total.
"""

from collections.abc import Hashable, Mapping
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.portfolio import calculations as calc
from app.portfolio.models import (
    AccountSlice,
    BrokerName,
    ConsolidatedHolding,
    Exchange,
    NormalizedHolding,
    PortfolioSummary,
    Security,
    SecurityIdentity,
)


class AccountMeta(BaseModel):
    """Display metadata for an account known to the consolidator."""

    model_config = ConfigDict(frozen=True)

    name: str
    broker: BrokerName


_UNKNOWN_ACCOUNT = AccountMeta(name="Unknown", broker=BrokerName.KITE)


def consolidation_key(identity: SecurityIdentity) -> Hashable:
    """Equity groups on ISIN so NSE+BSE listings merge; derivatives group fully."""
    if identity.instrument_type.value == "EQUITY" and identity.isin:
        return ("isin", identity.isin)
    return (
        "derivative",
        identity.exchange.value,
        identity.tradingsymbol,
        identity.expiry,
        identity.strike,
        identity.option_type,
    )


def consolidate(
    holdings: list[NormalizedHolding],
    *,
    account_meta: Mapping[UUID, AccountMeta] | None = None,
    security_names: Mapping[SecurityIdentity, str] | None = None,
) -> list[ConsolidatedHolding]:
    """Group normalized holdings by security identity and aggregate."""
    groups: dict[Hashable, list[NormalizedHolding]] = {}
    for holding in holdings:
        groups.setdefault(consolidation_key(holding.identity), []).append(holding)

    meta = account_meta or {}
    names = security_names or {}
    return [_aggregate(lots, meta, names) for lots in groups.values()]


def _aggregate(
    lots: list[NormalizedHolding],
    account_meta: Mapping[UUID, AccountMeta],
    security_names: Mapping[SecurityIdentity, str],
) -> ConsolidatedHolding:
    # Canonical identity prefers the NSE listing when the group spans exchanges.
    identity = _canonical_identity(lots)
    company_name = security_names.get(identity)
    total_qty = sum((lot.quantity for lot in lots), Decimal("0"))
    # Cost basis is the exact sum of lot costs; WAC is derived from it so the
    # total is never degraded by a rounded division.
    invested = sum(
        (calc.invested_value(lot.quantity, lot.average_cost) for lot in lots), Decimal("0")
    )
    avg_cost = invested / total_qty if total_qty else Decimal("0")

    quote = _resolve_quote(lots)
    ltp = quote.last_price if quote is not None else None
    prev_close = quote.prev_close if quote is not None else None

    stale = ltp is None
    effective_price = ltp if ltp is not None else avg_cost
    value = calc.current_value(total_qty, effective_price)
    pnl = calc.unrealized_pnl(value, invested)

    day: Decimal | None = None
    if ltp is not None and prev_close is not None:
        day = calc.day_pnl(total_qty, ltp, prev_close)

    slices = [
        AccountSlice(
            account_id=lot.account_id,
            account_name=account_meta.get(lot.account_id, _UNKNOWN_ACCOUNT).name,
            broker=account_meta.get(lot.account_id, _UNKNOWN_ACCOUNT).broker,
            quantity=lot.quantity,
            average_cost=lot.average_cost,
            invested_value=calc.invested_value(lot.quantity, lot.average_cost),
        )
        for lot in lots
    ]

    return ConsolidatedHolding(
        security=Security(identity=identity, company_name=company_name),
        quantity=total_qty,
        average_cost=avg_cost,
        invested_value=invested,
        ltp=ltp,
        prev_close=prev_close,
        current_value=value,
        unrealized_pnl=pnl,
        pnl_percent=calc.pnl_percent(pnl, invested),
        day_pnl=day,
        stale=stale,
        accounts=slices,
    )


def _canonical_identity(lots: list[NormalizedHolding]) -> SecurityIdentity:
    """Prefer the NSE-listed identity when a group spans exchanges."""
    return min(lots, key=lambda lot: lot.identity.exchange is not Exchange.NSE).identity


def _resolve_quote(lots: list[NormalizedHolding]) -> NormalizedHolding | None:
    """Keep LTP and previous close paired from the freshest usable quote."""
    candidates = [lot for lot in lots if lot.last_price is not None]
    if not candidates:
        candidates = [lot for lot in lots if lot.prev_close is not None]
    return max(
        candidates,
        key=lambda lot: (lot.as_of, lot.identity.exchange is Exchange.NSE),
        default=None,
    )


def summarize(consolidated: list[ConsolidatedHolding]) -> PortfolioSummary:
    invested = sum((h.invested_value for h in consolidated), Decimal("0"))
    value = sum((h.current_value or h.invested_value for h in consolidated), Decimal("0"))
    pnl = calc.unrealized_pnl(value, invested)
    has_day = any(h.day_pnl is not None for h in consolidated)
    day: Decimal | None = (
        sum((h.day_pnl for h in consolidated if h.day_pnl is not None), Decimal("0"))
        if has_day
        else None
    )
    return PortfolioSummary(
        invested_value=invested,
        current_value=value,
        unrealized_pnl=pnl,
        pnl_percent=calc.pnl_percent(pnl, invested),
        day_pnl=day,
        day_pnl_percent=calc.pnl_percent(day, value - day) if day is not None else None,
        holdings_count=len(consolidated),
        stale_accounts=sum(1 for h in consolidated if h.stale),
    )
