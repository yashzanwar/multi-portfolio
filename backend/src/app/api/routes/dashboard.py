"""Dashboard, holdings, portfolio, and broker routes."""

from collections import defaultdict
from dataclasses import asdict
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select

from app.api.deps import get_state
from app.api.schemas import (
    AccountOut,
    AllocationOut,
    BrokerOut,
    DashboardOut,
    HoldingDetailOut,
    HoldingOut,
    NetWorthOut,
    PerformanceOut,
    PerformancePointOut,
    PortfolioSummaryOut,
    PositionOut,
    PositionsOut,
    PositionsSummaryOut,
)
from app.db.models import Account, PortfolioSnapshot
from app.mf.portfolio import MfPortfolio, load_portfolio
from app.portfolio.models import ConsolidatedHolding, PortfolioSummary
from app.portfolio.money import quantize_rate
from app.services.account_service import session_needs_reconnect
from app.services.positions import build_positions_view

router = APIRouter(prefix="/api", tags=["portfolio"])


def _holding_out(h: ConsolidatedHolding) -> HoldingOut:
    return HoldingOut(
        security_id=str(h.security.id),
        symbol=h.security.identity.tradingsymbol,
        company_name=h.security.company_name,
        isin=h.security.identity.isin,
        quantity=h.quantity,
        average_cost=h.average_cost,
        ltp=h.ltp,
        invested_value=h.invested_value,
        current_value=h.current_value,
        pnl=h.unrealized_pnl,
        pnl_percent=h.pnl_percent,
        day_pnl=h.day_pnl,
        stale=h.stale,
    )


def _summary_out(s: PortfolioSummary) -> PortfolioSummaryOut:
    return PortfolioSummaryOut(
        invested_value=s.invested_value,
        current_value=s.current_value,
        unrealized_pnl=s.unrealized_pnl,
        pnl_percent=s.pnl_percent,
        day_pnl=s.day_pnl,
        day_pnl_percent=s.day_pnl_percent,
        holdings_count=s.holdings_count,
        stale_accounts=s.stale_accounts,
        updated_at=s.updated_at,
    )


@router.get("/dashboard")
async def dashboard() -> DashboardOut:
    state = get_state()
    if state.valuation is None or state.valuation.summary is None:
        raise HTTPException(503, "Portfolio is still loading.")
    summary = state.valuation.summary
    holdings = state.valuation.holdings

    allocation = await _allocation_by_broker(holdings)
    top = sorted(holdings, key=lambda h: h.current_value or Decimal("0"), reverse=True)[:5]
    accounts = await _list_accounts()
    async with state.session_factory() as db:
        funds = await load_portfolio(db)
    net_worth = _net_worth(summary, funds)
    if funds.schemes:
        allocation = _with_mutual_funds(allocation, funds.totals.current_value)

    return DashboardOut(
        summary=_summary_out(summary),
        net_worth=net_worth,
        allocation=allocation,
        top_holdings=[_holding_out(h) for h in top],
        accounts=accounts,
    )


def _net_worth(stocks: PortfolioSummary, funds: MfPortfolio) -> NetWorthOut:
    mf = funds.totals
    value = stocks.current_value + mf.current_value
    invested = stocks.invested_value + mf.invested
    pnl = value - invested
    day = (stocks.day_pnl or Decimal("0")) + mf.day_change
    return NetWorthOut(
        current_value=value,
        invested_value=invested,
        pnl=pnl,
        pnl_percent=quantize_rate(pnl / invested * 100) if invested else None,
        day_pnl=day,
        day_pnl_percent=quantize_rate(day / (value - day) * 100) if value - day else None,
        stocks_value=stocks.current_value,
        mutual_funds_value=mf.current_value,
        mutual_funds_xirr=mf.xirr,
    )


def _with_mutual_funds(allocation: list[AllocationOut], mf_value: Decimal) -> list[AllocationOut]:
    rows = [(a.broker, a.current_value) for a in allocation] + [("mutual_funds", mf_value)]
    total = sum((v for _, v in rows), Decimal("0"))
    return [
        AllocationOut(
            broker=broker,
            current_value=value,
            weight_percent=(value / total * 100) if total else Decimal("0"),
        )
        for broker, value in sorted(rows, key=lambda kv: kv[1], reverse=True)
    ]


@router.get("/holdings")
async def list_holdings(
    q: str | None = None,
    broker: str | None = None,
    profitable: bool | None = None,
    sort: str = Query(
        "current_value", pattern="^(current_value|pnl|pnl_percent|day_pnl|quantity|symbol)$"
    ),
    order: str = Query("desc", pattern="^(asc|desc)$"),
) -> list[HoldingOut]:
    state = get_state()
    if state.valuation is None:
        raise HTTPException(503, "Portfolio is still loading.")
    holdings = state.valuation.holdings

    if q:
        needle = q.lower()
        holdings = [
            h
            for h in holdings
            if needle in h.security.identity.tradingsymbol.lower()
            or (h.security.company_name and needle in h.security.company_name.lower())
        ]
    if broker:
        holdings = [h for h in holdings if any(s.broker.value == broker for s in h.accounts)]
    if profitable is not None:
        holdings = [h for h in holdings if (h.unrealized_pnl or Decimal("0")) >= 0 == profitable]

    key_map = {
        "current_value": lambda h: h.current_value or Decimal("0"),
        "pnl": lambda h: h.unrealized_pnl or Decimal("0"),
        "pnl_percent": lambda h: h.pnl_percent or Decimal("0"),
        "day_pnl": lambda h: h.day_pnl or Decimal("0"),
        "quantity": lambda h: h.quantity,
        "symbol": lambda h: h.security.identity.tradingsymbol,
    }
    holdings = sorted(holdings, key=key_map[sort], reverse=(order == "desc" and sort != "symbol"))
    if sort == "symbol":
        holdings = sorted(holdings, key=key_map["symbol"], reverse=(order == "desc"))
    return [_holding_out(h) for h in holdings]


@router.get("/holdings/{symbol}")
async def holding_detail(symbol: str) -> HoldingDetailOut:
    state = get_state()
    if state.valuation is None:
        raise HTTPException(503, "Portfolio is still loading.")
    match = next(
        (
            h
            for h in state.valuation.holdings
            if h.security.identity.tradingsymbol == symbol.upper()
        ),
        None,
    )
    if match is None:
        raise HTTPException(404, "Security not held.")
    base = _holding_out(match)
    return HoldingDetailOut(
        **base.model_dump(),
        prev_close=match.prev_close,
        accounts=[
            {
                "account_id": str(s.account_id),
                "account_name": s.account_name,
                "broker": s.broker.value,
                "quantity": s.quantity,
                "average_cost": s.average_cost,
                "invested_value": s.invested_value,
            }
            for s in match.accounts
        ],
    )


@router.get("/positions")
async def list_positions(
    q: str | None = None,
    position_type: str | None = Query(default=None, pattern="^(DELIVERY|INTRADAY|FNO)$"),
    broker: str | None = Query(default=None, pattern="^(kite|angel_one|upstox)$"),
    account_id: str | None = None,
) -> PositionsOut:
    state = get_state()
    if state.positions is None:
        raise HTTPException(503, "Positions are still loading.")
    view = build_positions_view(
        state.positions.positions,
        query=q,
        position_type=position_type,
        broker=broker,
        account_id=account_id,
    )
    return PositionsOut(
        items=[PositionOut(**asdict(item)) for item in view.items],
        summary=PositionsSummaryOut(**asdict(view.summary)),
    )


@router.get("/portfolio/allocation")
async def portfolio_allocation() -> list[AllocationOut]:
    state = get_state()
    if state.valuation is None:
        raise HTTPException(503, "Portfolio is still loading.")
    return await _allocation_by_broker(state.valuation.holdings)


@router.get("/portfolio/performance")
async def portfolio_performance(
    range: str = Query("1M", pattern="^(1D|1W|1M|3M|6M|1Y|ALL)$"),
) -> PerformanceOut:
    state = get_state()
    async with state.session_factory() as db:
        rows = (
            (await db.execute(select(PortfolioSnapshot).order_by(PortfolioSnapshot.captured_on)))
            .scalars()
            .all()
        )

    days = {"1D": 2, "1W": 7, "1M": 31, "3M": 93, "6M": 186, "1Y": 366}
    if range != "ALL" and rows:
        cutoff_days = days[range]
        today = date.today()
        rows = [r for r in rows if (today - r.captured_on).days <= cutoff_days]

    points = [
        PerformancePointOut(
            captured_on=r.captured_on.isoformat(),
            current_value=r.current_value,
            invested_value=r.invested_value,
            pnl=r.unrealized_pnl,
        )
        for r in rows
    ]
    return PerformanceOut(range=range, points=points, has_history=len(points) >= 2)


@router.get("/brokers")
async def list_brokers() -> list[BrokerOut]:
    return [
        BrokerOut(name="kite", display_name="Zerodha Kite", auth_kind="oauth_redirect"),
        BrokerOut(name="angel_one", display_name="Angel One", auth_kind="automated_totp"),
        BrokerOut(name="upstox", display_name="Upstox", auth_kind="oauth_redirect"),
        BrokerOut(name="groww", display_name="Groww", auth_kind="automated_totp"),
    ]


async def _list_accounts() -> list[AccountOut]:
    state = get_state()
    async with state.session_factory() as db:
        accounts = (await db.execute(select(Account).order_by(Account.created_at))).scalars().all()
        expired = [account for account in accounts if session_needs_reconnect(account)]
        for account in expired:
            account.status = "needs_reconnect"
        if expired:
            await db.commit()
    return [
        AccountOut(
            id=a.id,
            broker=a.broker,
            nickname=a.nickname,
            masked_account_id=a.masked_account_id,
            status=a.status,
            last_sync_at=a.last_sync_at,
            enabled=a.enabled,
        )
        for a in accounts
    ]


async def _allocation_by_broker(holdings: list[ConsolidatedHolding]) -> list[AllocationOut]:
    by_broker: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    for h in holdings:
        value = h.current_value or h.invested_value
        if not h.accounts:
            continue
        # Attribute value pro-rata by each account's quantity share.
        total_qty = h.quantity or Decimal("1")
        for s in h.accounts:
            by_broker[s.broker.value] += value * (s.quantity / total_qty)

    total = sum(by_broker.values(), Decimal("0"))
    return [
        AllocationOut(
            broker=broker,
            current_value=value,
            weight_percent=(value / total * 100) if total else Decimal("0"),
        )
        for broker, value in sorted(by_broker.items(), key=lambda kv: kv[1], reverse=True)
    ]
