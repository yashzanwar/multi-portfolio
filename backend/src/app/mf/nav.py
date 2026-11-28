"""Daily NAVs from AMFI's public NAVAll.txt (every open-ended scheme, ~1.5 MB)."""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.brokers.base import system_ssl_context
from app.brokers.errors import BrokerError
from app.db.models import MfHolding
from app.logging import get_logger
from app.mf.cas_import import apply_nav

log = get_logger(__name__)

NAV_URL = "https://portal.amfiindia.com/spages/NAVAll.txt"


def parse_nav_file(text: str) -> dict[str, tuple[Decimal, date]]:
    """Map scheme code AND each ISIN -> (nav, date).

    Lines: Scheme Code;ISIN Div Payout/Growth;ISIN Div Reinvestment;Scheme Name;NAV;Date
    """
    out: dict[str, tuple[Decimal, date]] = {}
    for line in text.splitlines():
        parts = line.strip().split(";")
        if len(parts) != 6 or not parts[0].strip().isdigit():
            continue
        try:
            nav = Decimal(parts[4].strip())
            day = datetime.strptime(parts[5].strip(), "%d-%b-%Y").date()
        except (InvalidOperation, ValueError):
            continue
        for key in (parts[0], parts[1], parts[2]):
            key = key.strip()
            if key and key != "-":
                out[key] = (nav, day)
    return out


async def fetch_navs() -> dict[str, tuple[Decimal, date]]:
    try:
        async with httpx.AsyncClient(
            timeout=60, verify=system_ssl_context(), follow_redirects=True
        ) as client:
            resp = await client.get(NAV_URL)
            resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise BrokerError("Could not download NAVs from AMFI.", broker="amfi",
                          detail=str(exc)[:200]) from exc
    return parse_nav_file(resp.text)


async def update_navs(db: AsyncSession) -> int:
    """Refresh every MF holding's NAV; returns how many moved to a newer date."""
    holdings = (await db.execute(select(MfHolding))).scalars().all()
    if not holdings:
        return 0
    navs = await fetch_navs()
    updated = 0
    for row in holdings:
        found = navs.get(row.amfi_code or "") or navs.get(row.isin)
        if found is None:
            continue
        before = row.nav_date
        apply_nav(row, *found)
        if row.nav_date != before:
            updated += 1
    await db.commit()
    log.info("mf_nav.updated", holdings=len(holdings), newer=updated)
    return updated
