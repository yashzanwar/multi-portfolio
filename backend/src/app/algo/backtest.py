"""Event-driven backtester. Replays frames through the *same* strategy,
risk and executor code used live, with PaperBroker filling against the
replayed bid/ask."""

import math
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from itertools import groupby, pairwise
from pathlib import Path
from typing import Any

from app.algo.broker import PaperBroker
from app.algo.config import AlgoConfig
from app.algo.costs import arb_round_trip_cost
from app.algo.executor import PairExecutor
from app.algo.market_events import MarketFlags
from app.algo.models import ArbPair, Quote
from app.algo.recorder import read_recording
from app.algo.risk import RiskState, approve
from app.algo.strategy import OpenLegs, evaluate, exit_reason, mark_to_market

EARLY_EXITS = ("converged", "low_remaining")
Frame = tuple[datetime, list[tuple[ArbPair, Quote, Quote]], Decimal | None]


@dataclass
class _SimTrade:
    pair: ArbPair
    qty: int
    spot_entry: Decimal
    fut_entry: Decimal
    capital: Decimal
    opened_at: datetime
    expected_annual: Decimal

    @property
    def legs(self) -> OpenLegs:
        return OpenLegs(self.pair.expiry, self.qty, self.spot_entry, self.fut_entry)


@dataclass
class BacktestTrade:
    symbol: str
    expiry: str
    qty: int
    opened_at: str
    closed_at: str
    entry_basis: str
    exit_basis: str
    gross_pnl: str
    costs: str
    net_pnl: str
    capital: str
    days_held: int
    annual_return_pct: str
    expected_annual_pct: str
    exit_reason: str


@dataclass
class BacktestResult:
    summary: dict[str, Any]
    equity_curve: list[dict[str, Any]] = field(default_factory=list)
    monthly_returns: list[dict[str, Any]] = field(default_factory=list)
    trades: list[BacktestTrade] = field(default_factory=list)


def recording_frames(paths: Iterable[Path]) -> Iterable[Frame]:
    for path in paths:
        for ts, group in groupby(read_recording(path), key=lambda item: item[0]):
            yield ts, [row for _, row in group], None


async def run_backtest(
    frames: Iterable[Frame],
    cfg: AlgoConfig,
    *,
    intraday: bool,
    flags_for: Callable[[date], MarketFlags] | None = None,
) -> BacktestResult:
    """intraday=True for recorded bid/ask (depth + session windows enforced);
    False for daily closes (one decision per day at the close)."""
    check_depth = intraday
    cfg = cfg.model_copy(update={"enabled": True, "kill_switch": False})
    quotes: dict[str, Quote] = {}
    broker = PaperBroker(quotes.get, check_depth=check_depth)
    sim_cfg = cfg.model_copy(update={"fut_leg_timeout_sec": 0, "spot_leg_timeout_sec": 0})
    executor = PairExecutor(broker, quotes.get, sim_cfg, poll_seconds=0)

    open_trades: dict[str, _SimTrade] = {}
    last_rows: dict[str, tuple[ArbPair, Quote, Quote]] = {}
    realized = Decimal("0")
    day_realized: dict[date, Decimal] = {}
    trades: list[BacktestTrade] = []
    equity_by_day: dict[date, float] = {}
    bench_by_day: dict[date, float] = {}
    total_costs = Decimal("0")
    # Opportunities above the return threshold, counted once per pair per day,
    # by the reason they were rejected.
    filtered: Counter[str] = Counter()
    seen_filtered: set[tuple[date, str]] = set()

    for now, rows, bench in frames:
        today = now.date()
        for pair, spot, fut in rows:
            quotes[pair.spot_token] = spot
            quotes[pair.fut_token] = fut
            last_rows[pair.key] = (pair, spot, fut)
        if bench is not None:
            bench_by_day[today] = float(bench)

        # Exits first.
        for key, trade in list(open_trades.items()):
            _, spot, fut = last_rows[key]
            if today > trade.pair.expiry:
                # Contract settled: futures converge to the stock price.
                fut = spot
                quotes[trade.pair.fut_token] = spot
            reason = exit_reason(trade.legs, spot, fut, now, cfg)
            if reason is None:
                continue
            result = await executor.exit(trade.pair, trade.qty)
            if result.status != "closed":
                continue
            spot_exit, fut_exit = result.spot.avg_price, result.fut.avg_price
            gross = (spot_exit - trade.spot_entry) * trade.qty + (
                trade.fut_entry - fut_exit
            ) * trade.qty
            costs = arb_round_trip_cost(
                qty=trade.qty,
                spot_entry=trade.spot_entry,
                fut_entry=trade.fut_entry,
                spot_exit=spot_exit,
                fut_exit=fut_exit,
                on=trade.opened_at.date(),
            )
            net = gross - costs
            realized += net
            total_costs += costs
            day_realized[today] = day_realized.get(today, Decimal("0")) + net
            held = max((now - trade.opened_at).days, 1)
            trades.append(
                BacktestTrade(
                    symbol=trade.pair.symbol,
                    expiry=trade.pair.expiry.isoformat(),
                    qty=trade.qty,
                    opened_at=trade.opened_at.isoformat(),
                    closed_at=now.isoformat(),
                    entry_basis=str(round(trade.fut_entry - trade.spot_entry, 2)),
                    exit_basis=str(round(fut_exit - spot_exit, 2)),
                    gross_pnl=str(round(gross, 2)),
                    costs=str(round(costs, 2)),
                    net_pnl=str(round(net, 2)),
                    capital=str(round(trade.capital, 2)),
                    days_held=held,
                    annual_return_pct=str(round(net / trade.capital * 100 * 365 / held, 2)),
                    expected_annual_pct=str(round(trade.expected_annual, 2)),
                    exit_reason=reason,
                )
            )
            del open_trades[key]

        # Entries, best annualised return first.
        if not intraday or cfg.entry_start <= now.time() <= cfg.entry_end:
            flags = flags_for(today) if flags_for else None
            opps = [
                evaluate(pair, spot, fut, today, cfg, check_depth=check_depth, flags=flags)
                for pair, spot, fut in rows
            ]
            for o in opps:
                if o.tradable or o.annual_return_pct < cfg.min_annual_return_pct:
                    continue
                if (today, o.pair.key) in seen_filtered:
                    continue
                seen_filtered.add((today, o.pair.key))
                for reason in o.reasons:
                    corp = reason.startswith("Corporate action")
                    filtered["Corporate action" if corp else reason] += 1
            for opp in sorted(
                (o for o in opps if o.tradable), key=lambda o: o.annual_return_pct, reverse=True
            ):
                state = RiskState(
                    open_trades=len(open_trades),
                    capital_in_use=sum(
                        (t.capital for t in open_trades.values()), Decimal("0")
                    ),
                    day_realized_pnl=day_realized.get(today, Decimal("0")),
                    open_symbols=frozenset(t.pair.symbol for t in open_trades.values()),
                )
                if not approve(opp, state, cfg).approved:
                    continue
                result = await executor.enter(opp.pair, opp.qty)
                if result.status != "open":
                    continue
                open_trades[opp.pair.key] = _SimTrade(
                    pair=opp.pair,
                    qty=result.qty,
                    spot_entry=result.spot.avg_price,
                    fut_entry=result.fut.avg_price,
                    capital=opp.capital_required,
                    opened_at=now,
                    expected_annual=opp.annual_return_pct,
                )

        mtm = sum(
            (
                mark_to_market(t.legs, last_rows[k][1], last_rows[k][2])
                for k, t in open_trades.items()
            ),
            Decimal("0"),
        )
        equity_by_day[today] = float(cfg.capital + realized + mtm)

    last_day = max(equity_by_day) if equity_by_day else None
    open_exposure = [
        (float(t.capital), max((last_day - t.opened_at.date()).days, 1))
        for t in open_trades.values()
        if last_day is not None
    ]
    report = _summarise(cfg, trades, equity_by_day, bench_by_day, total_costs, open_exposure)
    report.summary["filtered_opportunities"] = dict(filtered.most_common())
    return report


def _summarise(
    cfg: AlgoConfig,
    trades: list[BacktestTrade],
    equity_by_day: dict[date, float],
    bench_by_day: dict[date, float],
    total_costs: Decimal,
    open_exposure: list[tuple[float, int]],
) -> BacktestResult:
    still_open = len(open_exposure)
    capital = float(cfg.capital)
    days = sorted(equity_by_day)
    curve = [{"date": d.isoformat(), "equity": round(equity_by_day[d], 2)} for d in days]
    rets = [
        equity_by_day[b] / equity_by_day[a] - 1 for a, b in pairwise(days)
    ]
    final = equity_by_day[days[-1]] if days else capital
    total_ret = final / capital - 1
    span_days = (days[-1] - days[0]).days if len(days) > 1 else 0
    cagr = (1 + total_ret) ** (365 / span_days) - 1 if span_days > 0 and final > 0 else 0.0
    sharpe = None
    if len(rets) > 1:
        mean = sum(rets) / len(rets)
        sd = math.sqrt(sum((r - mean) ** 2 for r in rets) / (len(rets) - 1))
        sharpe = mean / sd * math.sqrt(252) if sd > 0 else None
    peak, max_dd = -math.inf, 0.0
    for d in days:
        peak = max(peak, equity_by_day[d])
        max_dd = min(max_dd, equity_by_day[d] / peak - 1)

    beta = None
    common = [d for d in days if d in bench_by_day]
    pairs = [
        (equity_by_day[b] / equity_by_day[a] - 1, bench_by_day[b] / bench_by_day[a] - 1)
        for a, b in pairwise(common)
    ]
    if len(pairs) > 2:
        mx = sum(p[1] for p in pairs) / len(pairs)
        my = sum(p[0] for p in pairs) / len(pairs)
        var = sum((p[1] - mx) ** 2 for p in pairs)
        if var > 0:
            beta = sum((p[1] - mx) * (p[0] - my) for p in pairs) / var

    monthly: dict[str, list[float]] = {}
    for d in days:
        monthly.setdefault(d.strftime("%Y-%m"), []).append(equity_by_day[d])
    month_rows = []
    prev = capital
    for month, values in monthly.items():
        month_rows.append({"month": month, "return_pct": round((values[-1] / prev - 1) * 100, 3)})
        prev = values[-1]

    deployment = _deployment_metrics(
        cfg,
        exposure=[(float(t.capital), t.days_held) for t in trades] + open_exposure,
        net_pnl=final - capital,
        span_days=span_days,
    )

    wins = [t for t in trades if Decimal(t.net_pnl) > 0]
    result_summary: dict[str, Any] = {
        "start": days[0].isoformat() if days else None,
        "end": days[-1].isoformat() if days else None,
        "trading_days": len(days),
        "capital": capital,
        "final_equity": round(final, 2),
        "net_pnl": round(final - capital, 2),
        "total_return_pct": round(total_ret * 100, 3),
        "cagr_pct": round(cagr * 100, 3),
        "sharpe": round(sharpe, 2) if sharpe is not None else None,
        "max_drawdown_pct": round(max_dd * 100, 3),
        "beta_to_nifty": round(beta, 3) if beta is not None else None,
        "trades": len(trades),
        "win_rate_pct": round(len(wins) / len(trades) * 100, 1) if trades else None,
        "avg_days_held": round(sum(t.days_held for t in trades) / len(trades), 1)
        if trades
        else None,
        "early_exit_pct": round(
            sum(t.exit_reason in EARLY_EXITS for t in trades) / len(trades) * 100, 1
        )
        if trades
        else None,
        "total_costs": round(float(total_costs), 2),
        "open_at_end": still_open,
        **deployment,
    }
    return BacktestResult(result_summary, curve, month_rows, trades)


def _deployment_metrics(
    cfg: AlgoConfig,
    *,
    exposure: list[tuple[float, int]],
    net_pnl: float,
    span_days: int,
) -> dict[str, Any]:
    """How hard the capital worked, and what idle cash could have earned.

    - in_trade_annual_return_pct: net P&L / capital-days actually in trades x 365.
    - capital_utilisation_pct: capital-days in trades / (capital x calendar days).
    - blended_cagr_pct: trade P&L plus idle-cash interest, where capital is
      treated as locked for `settlement_buffer_days` before and after each trade.
    """
    capital = float(cfg.capital)
    buffer = cfg.settlement_buffer_days
    trade_capital_days = sum(c * d for c, d in exposure)
    locked_capital_days = sum(c * (d + 2 * buffer) for c, d in exposure)
    total_capital_days = capital * span_days
    idle_capital_days = max(total_capital_days - locked_capital_days, 0.0)
    idle_rate = float(cfg.idle_cash_yield_pct) / 100
    idle_interest = idle_capital_days * idle_rate / 365
    blended_final = capital + net_pnl + idle_interest
    blended_cagr = (
        (blended_final / capital) ** (365 / span_days) - 1
        if span_days > 0 and blended_final > 0
        else 0.0
    )
    return {
        "in_trade_annual_return_pct": round(net_pnl / trade_capital_days * 365 * 100, 2)
        if trade_capital_days > 0
        else None,
        "capital_utilisation_pct": round(trade_capital_days / total_capital_days * 100, 2)
        if total_capital_days > 0
        else None,
        "days_in_trades": sum(d for _, d in exposure),
        "idle_cash_yield_pct": float(cfg.idle_cash_yield_pct),
        "settlement_buffer_days": buffer,
        "idle_interest": round(idle_interest, 2),
        "blended_net_pnl": round(net_pnl + idle_interest, 2),
        "blended_cagr_pct": round(blended_cagr * 100, 3),
    }
