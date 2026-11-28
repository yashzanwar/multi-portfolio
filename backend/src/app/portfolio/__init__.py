"""Domain core: canonical models, consolidation, and financial calculations.

Pure module — no I/O, no framework imports. Backend is the sole source of
financial truth; the frontend never derives money values itself.
"""

from app.portfolio.calculations import (
    current_value,
    day_pnl,
    invested_value,
    pnl_percent,
    unrealized_pnl,
    weighted_average_cost,
)
from app.portfolio.consolidator import consolidate
from app.portfolio.models import (
    AccountAllocation,
    ConsolidatedHolding,
    Exchange,
    InstrumentType,
    NormalizedHolding,
    NormalizedPosition,
    PortfolioSummary,
    Security,
    SecurityIdentity,
)

__all__ = [
    "AccountAllocation",
    "ConsolidatedHolding",
    "Exchange",
    "InstrumentType",
    "NormalizedHolding",
    "NormalizedPosition",
    "PortfolioSummary",
    "Security",
    "SecurityIdentity",
    "consolidate",
    "current_value",
    "day_pnl",
    "invested_value",
    "pnl_percent",
    "unrealized_pnl",
    "weighted_average_cost",
]
