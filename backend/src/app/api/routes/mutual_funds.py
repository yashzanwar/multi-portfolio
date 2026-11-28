"""Mutual funds: holdings valued at the latest AMFI NAV, CAS refresh and upload."""

from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from app.api.deps import get_state
from app.db.models import IntegrationCredential, MfTransaction
from app.mf.analytics import display_name
from app.mf.portfolio import MfSchemeOut, MfTotalsOut, load_portfolio
from app.security.secrets import encrypt
from app.services import mutual_funds as mf
from app.services.integrations import gmail_address

router = APIRouter(prefix="/api/mf", tags=["mutual-funds"])

MAX_PDF_BYTES = 20 * 1024 * 1024


class MfSyncOut(BaseModel):
    running: bool
    status: str | None = None
    step: str | None = None
    error: str | None = None
    reference: str | None = None
    started_at: datetime | None = None
    last_success_at: datetime | None = None


class MfOut(BaseModel):
    configured: bool
    gmail_configured: bool
    history_complete: bool
    totals: MfTotalsOut
    allocation: dict[str, Decimal]
    schemes: list[MfSchemeOut]
    sync: MfSyncOut


class MfTransactionOut(BaseModel):
    date: date
    isin: str
    name: str
    scheme: str
    folio: str
    type: str
    amount: Decimal | None
    units: Decimal | None
    nav: Decimal | None


class MfSettingsIn(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")
    pdf_password: str = Field(min_length=8, max_length=64)


class MfSettingsOut(BaseModel):
    configured: bool
    email: str | None = None


@router.get("")
async def mutual_funds() -> MfOut:
    state = get_state()
    async with state.session_factory() as db:
        portfolio = await load_portfolio(db)
    run = await mf.latest_run(state)
    return MfOut(
        configured=await mf.cams_settings(state) is not None,
        gmail_configured=await gmail_address(state) is not None,
        totals=portfolio.totals,
        allocation=portfolio.allocation,
        schemes=portfolio.schemes,
        history_complete=portfolio.history_complete,
        sync=MfSyncOut(
            running=mf.is_running(),
            status=run.status if run else None,
            step=run.step if run else None,
            error=run.error if run else None,
            reference=run.reference if run else None,
            started_at=run.started_at if run else None,
            last_success_at=await mf.last_success(state),
        ),
    )


@router.get("/transactions")
async def transactions(
    isin: str | None = None, limit: int = Query(default=200, le=2000)
) -> list[MfTransactionOut]:
    query = select(MfTransaction).order_by(MfTransaction.txn_date.desc()).limit(limit)
    if isin:
        query = query.where(MfTransaction.isin == isin)
    async with get_state().session_factory() as db:
        rows = (await db.execute(query)).scalars().all()
    return [
        MfTransactionOut(
            date=t.txn_date,
            isin=t.isin,
            name=display_name(t.scheme)[0],
            scheme=t.scheme,
            folio=t.folio,
            type=t.txn_type,
            amount=t.amount,
            units=t.units,
            nav=t.nav,
        )
        for t in rows
    ]


@router.post("/refresh")
async def refresh(full: bool = Query(default=False)) -> dict[str, bool]:
    state = get_state()
    if await mf.cams_settings(state) is None:
        raise HTTPException(400, "Add your CAS email and PDF password first.")
    return {"started": mf.start_refresh(state, "manual", full_history=full)}


@router.post("/nav/refresh")
async def refresh_navs() -> dict[str, bool]:
    await mf.nav_job(get_state())
    return {"ok": True}


@router.post("/upload")
async def upload(request: Request, password: str | None = Query(default=None)) -> dict[str, int]:
    """Raw PDF body (Content-Type: application/pdf)."""
    pdf = await request.body()
    if not pdf.startswith(b"%PDF"):
        raise HTTPException(400, "That is not a PDF.")
    if len(pdf) > MAX_PDF_BYTES:
        raise HTTPException(413, "PDF too large.")
    schemes = await mf.import_upload(get_state(), pdf, password)
    return {"schemes": schemes}


@router.get("/settings")
async def settings() -> MfSettingsOut:
    found = await mf.cams_settings(get_state())
    return MfSettingsOut(configured=found is not None, email=found[0] if found else None)


@router.put("/settings")
async def save_settings(req: MfSettingsIn) -> MfSettingsOut:
    state = get_state()
    async with state.session_factory() as db:
        await db.merge(
            IntegrationCredential(
                name=mf.CAMS,
                username_encrypted=encrypt(req.email.strip()),
                secret_encrypted=encrypt(req.pdf_password),
            )
        )
        await db.commit()
    return MfSettingsOut(configured=True, email=req.email.strip())


@router.delete("/settings", status_code=204)
async def delete_settings() -> None:
    state = get_state()
    async with state.session_factory() as db:
        await db.execute(delete(IntegrationCredential).where(IntegrationCredential.name == mf.CAMS))
        await db.commit()
