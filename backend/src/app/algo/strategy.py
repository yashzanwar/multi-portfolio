"""Cash-futures arbitrage: buy stock, sell its futures, collect the basis.

All maths is Decimal and side-aware: entry uses the prices we can actually
trade at (stock ask, futures bid); exit uses stock bid, futures ask.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from app.algo.config import AlgoConfig
from app.algo.costs import arb_round_trip_cost
from app.algo.market_events import MarketFlags
from app.algo.models import ArbPair, Opportunity, Quote

D = Decimal
HUNDRED = D("100")
DAYS_PER_YEAR = D("365")


def capital_required(spot_price: Decimal, fut_price: Decimal, qty: int, cfg: AlgoConfig) -> Decimal:
    return spot_price * qty + fut_price * qty * cfg.futures_margin_pct / HUNDRED


def evaluate(
    pair: ArbPair,
    spot: Quote,
    fut: Quote,
    today: date,
    cfg: AlgoConfig,
    *,
    check_depth: bool = True,
    flags: MarketFlags | None = None,
) -> Opportunity:
    days = max((pair.expiry - today).days, 1)
    qty = pair.lot_size
    # Full-lot average prices across the visible depth (best price if no depth).
    spot_px = spot.buy_price(qty)
    fut_px = fut.sell_price(qty)
    basis = fut_px - spot_px
    basis_pct = basis / spot_px * HUNDRED if spot_px > 0 else D("0")
    fair_fut = spot.mid * (1 + cfg.risk_free_rate_pct / HUNDRED * D(days) / DAYS_PER_YEAR)
    excess = fut_px - fair_fut
    gross = basis * qty

    # At expiry futures converge to spot; we exit near the stock price and
    # pay half the current spread on each leg again.
    exit_px = spot.mid
    costs = arb_round_trip_cost(
        qty=qty,
        spot_entry=spot_px,
        fut_entry=fut_px,
        spot_exit=exit_px,
        fut_exit=exit_px,
        on=today,
    )
    exit_slippage = ((spot.ask - spot.bid) + (fut.ask - fut.bid)) / 2 * qty
    costs += exit_slippage
    net = gross - costs
    capital = capital_required(spot_px, fut_px, qty, cfg)
    ret = net / capital * HUNDRED if capital > 0 else D("0")
    annual = ret * DAYS_PER_YEAR / D(days)

    reasons: list[str] = []
    if pair.symbol in cfg.blocklist:
        reasons.append("Blocklisted")
    if spot.bid <= 0 or spot.ask <= 0 or fut.bid <= 0 or fut.ask <= 0:
        reasons.append("No quote")
    if annual < cfg.min_annual_return_pct:
        reasons.append(f"Below {cfg.min_annual_return_pct}%")
    if excess <= 0:
        reasons.append("Not above fair value")
    if spot.spread_pct > cfg.max_spread_pct or fut.spread_pct > cfg.max_spread_pct:
        reasons.append("Wide spread")
    if check_depth and not _has_depth(spot, fut, qty):
        reasons.append("Low liquidity")
    if days < cfg.min_days_to_expiry:
        reasons.append("Too close to expiry")
    if days > cfg.max_days_to_expiry:
        reasons.append("Too far from expiry")
    if capital > cfg.capital * cfg.max_capital_per_trade_pct / HUNDRED:
        reasons.append("Too much capital")
    if basis_pct > cfg.max_basis_pct or annual > cfg.max_annual_return_pct:
        reasons.append("Outlier gap")
    if flags is not None:
        if cfg.skip_fno_ban:
            if flags.banned is None:
                reasons.append("Ban list unavailable")
            elif pair.symbol in flags.banned:
                reasons.append("F&O ban")
        if cfg.skip_corporate_actions:
            action = flags.action_before(pair.symbol, today, pair.expiry)
            if action is not None:
                reasons.append(f"Corporate action {action.ex_date:%d-%b}: {action.subject}"[:80])

    return Opportunity(
        pair=pair,
        spot=spot,
        fut=fut,
        days_to_expiry=days,
        qty=qty,
        basis=basis,
        basis_pct=basis_pct,
        fair_fut=fair_fut,
        excess=excess,
        gross_pnl=gross,
        costs=costs,
        net_pnl=net,
        capital_required=capital,
        return_pct=ret,
        annual_return_pct=annual,
        tradable=not reasons,
        reasons=reasons,
    )


def _has_depth(spot: Quote, fut: Quote, qty: int) -> bool:
    spot_ok = (
        spot.avg_price(spot.asks, qty) is not None if spot.asks else spot.ask_qty >= qty
    )
    fut_ok = fut.avg_price(fut.bids, qty) is not None if fut.bids else fut.bid_qty >= qty
    return spot_ok and fut_ok


@dataclass(frozen=True)
class OpenLegs:
    """What an open arb position needs for exit decisions and mark-to-market."""

    expiry: date
    qty: int
    spot_entry: Decimal
    fut_entry: Decimal


def exit_basis(spot: Quote, fut: Quote) -> Decimal:
    """Basis we would pay to close: buy futures at ask, sell stock at bid."""
    return fut.ask - spot.bid


def mark_to_market(legs: OpenLegs, spot: Quote, fut: Quote) -> Decimal:
    """P&L if both legs were closed now at executable prices (before costs)."""
    return (spot.bid - legs.spot_entry) * legs.qty + (legs.fut_entry - fut.ask) * legs.qty


def remaining_annual_pct(spot: Quote, fut: Quote, expiry: date, today: date) -> Decimal:
    """Gap still to be earned if held to expiry, annualised over the days left."""
    if spot.bid <= 0:
        return D("0")
    days_left = max((expiry - today).days, 1)
    return exit_basis(spot, fut) / spot.bid * HUNDRED * DAYS_PER_YEAR / D(days_left)


def exit_reason(
    legs: OpenLegs, spot: Quote, fut: Quote, now: datetime, cfg: AlgoConfig
) -> str | None:
    if cfg.kill_switch:
        return "kill_switch"
    today = now.date()
    if today > legs.expiry or (today == legs.expiry and now.time() >= cfg.expiry_exit_time):
        return "expiry"
    if spot.bid <= 0 or fut.ask <= 0:
        return None
    if exit_basis(spot, fut) <= 0:
        return "converged"
    if remaining_annual_pct(spot, fut, legs.expiry, today) < cfg.exit_hurdle_annual_pct:
        return "low_remaining"
    return None
