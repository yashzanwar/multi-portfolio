"""Realised (booked) gains for a financial year, normalised across brokers."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

# Tax buckets. "other" = mutual funds, buybacks, currency, commodity.
CATEGORIES = ("intraday", "short_term", "long_term", "fno", "other")


@dataclass(frozen=True)
class RealisedTrade:
    symbol: str
    isin: str | None
    category: str
    entry_date: date | None
    exit_date: date | None
    quantity: Decimal
    buy_value: Decimal
    sell_value: Decimal
    profit: Decimal

    @property
    def holding_days(self) -> int | None:
        if self.entry_date is None or self.exit_date is None:
            return None
        return (self.exit_date - self.entry_date).days


@dataclass
class RealisedReport:
    trades: list[RealisedTrade] = field(default_factory=list)
    charges: Decimal | None = None

    def summary(self) -> dict[str, Decimal]:
        totals: dict[str, Decimal] = defaultdict(Decimal)
        for trade in self.trades:
            totals[trade.category] += trade.profit
        out = {cat: totals[cat] for cat in CATEGORIES}
        out["total"] = sum((out[c] for c in CATEGORIES), Decimal("0"))
        return out


@dataclass(frozen=True)
class FinancialYear:
    """Indian FY, April to March. start=2026 means FY 2026-27."""

    start: int

    @classmethod
    def containing(cls, day: date) -> "FinancialYear":
        return cls(day.year if day.month >= 4 else day.year - 1)

    @property
    def label(self) -> str:
        return f"{self.start}-{str(self.start + 1)[-2:]}"

    @property
    def first_day(self) -> date:
        return date(self.start, 4, 1)

    @property
    def last_day(self) -> date:
        return date(self.start + 1, 3, 31)
