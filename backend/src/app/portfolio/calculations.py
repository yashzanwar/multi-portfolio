"""Financial calculations. Decimal-only; the sole arithmetic authority."""

from decimal import Decimal


def weighted_average_cost(lots: list[tuple[Decimal, Decimal]]) -> Decimal:
    """Weighted average cost over (quantity, average_cost) lots.

    Never an average of averages: sum(qty * avg) / sum(qty).
    """
    total_qty = sum(qty for qty, _ in lots)
    if total_qty == 0:
        return Decimal("0")
    total_cost = sum(qty * avg for qty, avg in lots)
    return total_cost / total_qty


def invested_value(quantity: Decimal, average_cost: Decimal) -> Decimal:
    return quantity * average_cost


def current_value(quantity: Decimal, ltp: Decimal) -> Decimal:
    return quantity * ltp


def unrealized_pnl(current_value: Decimal, invested: Decimal) -> Decimal:
    return current_value - invested


def pnl_percent(pnl: Decimal, invested: Decimal) -> Decimal | None:
    """Percent P&L against cost basis. None when the basis is zero (fully sold)."""
    if invested == 0:
        return None
    return (pnl / invested) * 100


def day_pnl(quantity: Decimal, ltp: Decimal, prev_close: Decimal) -> Decimal:
    """Day P&L = qty * (ltp - prev_close).

    Same-day buys are measured against prev close, so this may differ from the
    broker's intraday figure; documented behaviour.
    """
    return quantity * (ltp - prev_close)
