"""Pre-trade risk checks. Every entry must pass approve() first."""

from dataclasses import dataclass
from decimal import Decimal

from app.algo.config import AlgoConfig
from app.algo.models import Opportunity

HUNDRED = Decimal("100")


@dataclass
class RiskState:
    open_trades: int = 0
    capital_in_use: Decimal = Decimal("0")
    day_realized_pnl: Decimal = Decimal("0")
    open_symbols: frozenset[str] = frozenset()
    broker_available_cash: Decimal | None = None  # live mode only


@dataclass(frozen=True)
class RiskDecision:
    approved: bool
    reason: str = ""


def approve(opp: Opportunity, state: RiskState, cfg: AlgoConfig) -> RiskDecision:
    if cfg.kill_switch:
        return RiskDecision(False, "Kill switch on")
    if not cfg.enabled:
        return RiskDecision(False, "Algo disabled")
    if not opp.tradable:
        return RiskDecision(False, ", ".join(opp.reasons))
    if state.day_realized_pnl <= -cfg.daily_loss_limit:
        return RiskDecision(False, "Daily loss limit hit")
    if state.open_trades >= cfg.max_open_trades:
        return RiskDecision(False, "Max open trades")
    if opp.pair.symbol in state.open_symbols:
        return RiskDecision(False, "Already holding this stock")

    margin_part = opp.capital_required - opp.spot.ask * opp.qty
    needed = opp.capital_required + margin_part * cfg.margin_buffer_pct / HUNDRED
    free = cfg.capital - state.capital_in_use
    if needed > free:
        return RiskDecision(False, "Not enough algo capital")
    if state.broker_available_cash is not None and needed > state.broker_available_cash:
        return RiskDecision(False, "Not enough funds at broker")
    return RiskDecision(True)
