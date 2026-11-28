"""Valued MF portfolio (holdings x latest NAV, XIRR) shared by the MF page and dashboard."""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import MfHolding, MfTransaction
from app.mf.analytics import cash_flows, display_name, history_complete, xirr
from app.portfolio.money import quantize_money, quantize_rate


class MfFolioOut(BaseModel):
    folio: str
    units: Decimal
    cost: Decimal


class MfSchemeOut(BaseModel):
    isin: str
    name: str
    plan: str
    scheme: str
    amc: str
    category: str
    units: Decimal
    invested: Decimal
    current_value: Decimal | None
    pnl: Decimal | None
    pnl_percent: Decimal | None
    xirr: Decimal | None
    day_change: Decimal | None
    day_change_percent: Decimal | None
    nav: Decimal | None
    nav_date: date | None
    first_investment: date | None
    folios: list[MfFolioOut]


class MfTotalsOut(BaseModel):
    invested: Decimal
    current_value: Decimal
    pnl: Decimal
    pnl_percent: Decimal | None
    xirr: Decimal | None
    day_change: Decimal
    day_change_percent: Decimal | None
    nav_date: date | None


class MfPortfolio(BaseModel):
    totals: MfTotalsOut
    allocation: dict[str, Decimal]
    schemes: list[MfSchemeOut]
    history_complete: bool


def _pct(part: Decimal, whole: Decimal) -> Decimal | None:
    return quantize_rate(part / whole * 100) if whole else None


def build_portfolio(
    rows: list[MfHolding], txns: list[MfTransaction], today: date | None = None
) -> MfPortfolio:
    today = today or date.today()
    txns_by_isin: dict[str, list[MfTransaction]] = defaultdict(list)
    for t in txns:
        txns_by_isin[t.isin].append(t)
    by_isin: dict[str, list[MfHolding]] = defaultdict(list)
    for row in rows:
        by_isin[row.isin].append(row)

    schemes: list[MfSchemeOut] = []
    all_complete = True
    for isin, group in by_isin.items():
        first = max(group, key=lambda r: r.nav_date or date.min)
        units = sum((r.units for r in group), Decimal("0"))
        invested = sum((r.cost for r in group), Decimal("0"))
        nav, prev = first.nav, first.prev_nav
        value = units * nav if nav is not None else None
        pnl = value - invested if value is not None else None
        day = units * (nav - prev) if nav is not None and prev is not None else None
        fund_txns = txns_by_isin.get(isin, [])
        complete = history_complete(fund_txns, units)
        all_complete = all_complete and complete
        fund_xirr = (
            xirr([*cash_flows(fund_txns), (first.nav_date or today, value)])
            if complete and value is not None
            else None
        )
        name, plan = display_name(first.scheme)
        schemes.append(
            MfSchemeOut(
                isin=isin,
                name=name,
                plan=plan,
                scheme=first.scheme,
                amc=first.amc,
                category=first.category or "OTHER",
                units=units,
                invested=quantize_money(invested),
                current_value=quantize_money(value) if value is not None else None,
                pnl=quantize_money(pnl) if pnl is not None else None,
                pnl_percent=_pct(pnl, invested) if pnl is not None else None,
                xirr=fund_xirr,
                day_change=quantize_money(day) if day is not None else None,
                day_change_percent=_pct(nav - prev, prev) if nav is not None and prev else None,
                nav=nav,
                nav_date=first.nav_date,
                first_investment=min((t.txn_date for t in fund_txns if t.units), default=None),
                folios=[MfFolioOut(folio=r.folio, units=r.units, cost=r.cost) for r in group],
            )
        )
    schemes.sort(key=lambda s: s.current_value or s.invested, reverse=True)

    invested = sum((s.invested for s in schemes), Decimal("0"))
    value = sum((s.current_value or s.invested for s in schemes), Decimal("0"))
    day = sum((s.day_change or Decimal("0") for s in schemes), Decimal("0"))
    nav_date = max((s.nav_date for s in schemes if s.nav_date), default=None)
    # Portfolio XIRR includes funds already sold: every flow ever, plus today's value.
    portfolio_xirr = (
        xirr([*cash_flows(txns), (nav_date or today, value)]) if all_complete and schemes else None
    )
    allocation: dict[str, Decimal] = defaultdict(Decimal)
    for s in schemes:
        allocation[s.category] += s.current_value or s.invested
    return MfPortfolio(
        totals=MfTotalsOut(
            invested=invested,
            current_value=value,
            pnl=value - invested,
            pnl_percent=_pct(value - invested, invested),
            xirr=portfolio_xirr,
            day_change=day,
            day_change_percent=_pct(day, value - day),
            nav_date=nav_date,
        ),
        allocation={k: quantize_money(v) for k, v in allocation.items()},
        schemes=schemes,
        history_complete=all_complete,
    )


async def load_portfolio(db: AsyncSession) -> MfPortfolio:
    rows = list((await db.execute(select(MfHolding))).scalars().all())
    txns = list((await db.execute(select(MfTransaction))).scalars().all())
    return build_portfolio(rows, txns)
