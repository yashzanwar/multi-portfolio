"""Realised gains (booked P&L) per financial year."""

from dataclasses import asdict
from datetime import date

from fastapi import APIRouter, HTTPException, Query

from app.api.deps import get_state
from app.api.schemas import (
    FinancialYearOut,
    RealisedAccountOut,
    RealisedOut,
    RealisedStockOut,
    RealisedSummaryOut,
)
from app.portfolio.money import quantize_money
from app.portfolio.realised import FinancialYear
from app.services.realised import available_years, build_view, is_refreshing, start_refresh

router = APIRouter(prefix="/api/realised", tags=["realised"])


def _fy(start: int | None) -> FinancialYear:
    years = available_years(date.today())
    if start is None:
        return years[0]
    if start not in {y.start for y in years}:
        raise HTTPException(400, "Unsupported financial year.")
    return FinancialYear(start)


def _fy_out(fy: FinancialYear) -> FinancialYearOut:
    return FinancialYearOut(start=fy.start, label=fy.label)


def _money(values: dict) -> dict:  # type: ignore[type-arg]
    return {k: quantize_money(v) for k, v in values.items()}


@router.get("")
async def realised(fy: int | None = Query(default=None)) -> RealisedOut:
    year = _fy(fy)
    view = await build_view(get_state(), year)
    return RealisedOut(
        fy=_fy_out(year),
        available_years=[_fy_out(y) for y in available_years(date.today())],
        refreshing=is_refreshing(year),
        totals=RealisedSummaryOut(**_money(view.totals)),
        charges=quantize_money(view.charges),
        accounts=[
            RealisedAccountOut(
                account_id=a.account_id,
                account_name=a.account_name,
                broker=a.broker,
                status=a.status,
                error=a.error,
                fetched_at=a.fetched_at,
                summary=RealisedSummaryOut(**_money(a.summary)) if a.summary else None,
                charges=quantize_money(a.charges) if a.charges is not None else None,
            )
            for a in view.accounts
        ],
        stocks=[
            RealisedStockOut(
                **{
                    **asdict(s),
                    "buy_value": quantize_money(s.buy_value),
                    "sell_value": quantize_money(s.sell_value),
                    "profit": quantize_money(s.profit),
                }
            )
            for s in view.stocks
        ],
    )


@router.post("/refresh")
async def refresh(fy: int | None = Query(default=None)) -> dict[str, bool]:
    started = start_refresh(get_state(), _fy(fy))
    return {"refreshing": True, "started": started}
