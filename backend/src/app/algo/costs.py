"""Indian statutory charges + Angel One brokerage, per order leg.

Rates change by regulation; every rate lives in a dated schedule so backtests
use the rate that applied on the trade date. Verify against Angel One's
charges page before going live:
https://www.angelone.in/exchange-transaction-charges
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum


class Segment(StrEnum):
    EQUITY_DELIVERY = "EQ_DELIVERY"
    FUTURES = "FUT"


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


D = Decimal

# (effective_from, rate) pairs, newest last. Rates are fractions of turnover.
STT_FUTURES_SELL: list[tuple[date, Decimal]] = [
    (date(2000, 1, 1), D("0.000125")),
    (date(2024, 10, 1), D("0.0002")),
    # Union Budget 2026 raised futures STT to 0.05%. Verify before going live.
    (date(2026, 4, 1), D("0.0005")),
]
STT_DELIVERY = D("0.001")  # both buy and sell
STAMP_DELIVERY_BUY = D("0.00015")
STAMP_FUTURES_BUY = D("0.00002")
NSE_TXN_EQUITY: list[tuple[date, Decimal]] = [
    (date(2000, 1, 1), D("0.0000322")),
    (date(2024, 10, 1), D("0.0000297")),
]
NSE_TXN_FUTURES: list[tuple[date, Decimal]] = [
    (date(2000, 1, 1), D("0.0000188")),
    (date(2024, 10, 1), D("0.0000173")),
]
SEBI_FEE = D("0.000001")  # Rs 10 per crore
GST = D("0.18")
# Angel One: Rs 20 or 0.1% (whichever lower) for delivery, Rs 20 flat for F&O.
BROKERAGE_FLAT = D("20")
BROKERAGE_DELIVERY_PCT = D("0.001")
# Depository charge per scrip on a delivery sell day (Angel One ~Rs 20 + GST).
DP_CHARGE = D("20")


def _rate_on(schedule: list[tuple[date, Decimal]], on: date) -> Decimal:
    rate = schedule[0][1]
    for effective, value in schedule:
        if on >= effective:
            rate = value
    return rate


@dataclass(frozen=True)
class LegCost:
    brokerage: Decimal
    stt: Decimal
    exchange: Decimal
    sebi: Decimal
    stamp: Decimal
    gst: Decimal
    dp: Decimal

    @property
    def total(self) -> Decimal:
        return (
            self.brokerage + self.stt + self.exchange + self.sebi + self.stamp + self.gst + self.dp
        )


def leg_cost(segment: Segment, side: Side, turnover: Decimal, on: date) -> LegCost:
    if turnover <= 0:
        zero = D("0")
        return LegCost(zero, zero, zero, zero, zero, zero, zero)
    if segment is Segment.EQUITY_DELIVERY:
        brokerage = min(BROKERAGE_FLAT, turnover * BROKERAGE_DELIVERY_PCT)
        stt = turnover * STT_DELIVERY
        exchange = turnover * _rate_on(NSE_TXN_EQUITY, on)
        stamp = turnover * STAMP_DELIVERY_BUY if side is Side.BUY else D("0")
        dp = DP_CHARGE * (1 + GST) if side is Side.SELL else D("0")
    else:
        brokerage = BROKERAGE_FLAT
        stt = turnover * _rate_on(STT_FUTURES_SELL, on) if side is Side.SELL else D("0")
        exchange = turnover * _rate_on(NSE_TXN_FUTURES, on)
        stamp = turnover * STAMP_FUTURES_BUY if side is Side.BUY else D("0")
        dp = D("0")
    sebi = turnover * SEBI_FEE
    gst = (brokerage + exchange + sebi) * GST
    return LegCost(brokerage, stt, exchange, sebi, stamp, gst, dp)


def arb_round_trip_cost(
    *,
    qty: int,
    spot_entry: Decimal,
    fut_entry: Decimal,
    spot_exit: Decimal,
    fut_exit: Decimal,
    on: date,
) -> Decimal:
    """Buy spot + sell futures now, sell spot + buy futures at exit."""
    q = D(qty)
    return (
        leg_cost(Segment.EQUITY_DELIVERY, Side.BUY, spot_entry * q, on).total
        + leg_cost(Segment.FUTURES, Side.SELL, fut_entry * q, on).total
        + leg_cost(Segment.EQUITY_DELIVERY, Side.SELL, spot_exit * q, on).total
        + leg_cost(Segment.FUTURES, Side.BUY, fut_exit * q, on).total
    )
