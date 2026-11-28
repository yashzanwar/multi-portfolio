"""Parse a CAMS/KFintech CAS PDF and store it as the current MF snapshot."""

import asyncio
import io
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.brokers.errors import BrokerError
from app.db.models import MfHolding, MfScheme, MfTransaction
from app.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True)
class CasTransaction:
    txn_date: date
    txn_type: str
    description: str
    amount: Decimal | None
    units: Decimal | None
    nav: Decimal | None


@dataclass(frozen=True)
class CasScheme:
    folio: str
    amc: str
    isin: str
    amfi_code: str | None
    scheme: str
    category: str
    rta: str
    units: Decimal
    cost: Decimal
    nav: Decimal | None
    nav_date: date | None
    transactions: list[CasTransaction] = field(default_factory=list)


@dataclass(frozen=True)
class CasStatement:
    period_to: date
    schemes: list[CasScheme]


class CasParseError(BrokerError):
    code = "CAS_PARSE_FAILED"
    http_status = 422


def parse_cas(pdf: bytes, password: str) -> CasStatement:
    try:
        import casparser
    except ImportError as exc:  # pragma: no cover
        raise CasParseError("casparser is not installed.", broker="cams") from exc
    try:
        raw = casparser.read_cas_pdf(io.BytesIO(pdf), password)
    except Exception as exc:
        raise CasParseError(
            "Could not read the CAS PDF (wrong password or unsupported file).",
            broker="cams",
            detail=str(exc)[:200],
        ) from exc
    data: dict[str, Any] = raw.model_dump(mode="json") if hasattr(raw, "model_dump") else raw
    return statement_from_dict(data)


def statement_from_dict(data: dict[str, Any]) -> CasStatement:
    period_to = _date(data.get("statement_period", {}).get("to")) or date.today()
    schemes: list[CasScheme] = []
    for folio in data.get("folios", []):
        folio_no = str(folio.get("folio", "")).strip()
        for s in folio.get("schemes", []):
            isin = (s.get("isin") or "").strip()
            if not isin:
                continue
            valuation = s.get("valuation") or {}
            schemes.append(
                CasScheme(
                    folio=folio_no,
                    amc=folio.get("amc") or "",
                    isin=isin,
                    amfi_code=str(s["amfi"]) if s.get("amfi") else None,
                    scheme=" ".join(str(s.get("scheme", "")).split()),
                    category=s.get("type") or "",
                    rta=s.get("rta") or "",
                    units=_dec(s.get("close")) or Decimal("0"),
                    cost=_dec(valuation.get("cost")) or Decimal("0"),
                    nav=_dec(valuation.get("nav")),
                    nav_date=_date(valuation.get("date")),
                    transactions=[
                        CasTransaction(
                            txn_date=d,
                            txn_type=str(t.get("type") or ""),
                            description=" ".join(str(t.get("description") or "").split()),
                            amount=_dec(t.get("amount")),
                            units=_dec(t.get("units")),
                            nav=_dec(t.get("nav")),
                        )
                        for t in s.get("transactions", [])
                        if (d := _date(t.get("date"))) is not None
                    ],
                )
            )
    return CasStatement(period_to=period_to, schemes=schemes)


async def store_statement(db: AsyncSession, statement: CasStatement) -> int:
    """Replace MF holdings with the statement's balances and add new transactions."""
    existing = {
        (h.folio, h.isin): h for h in (await db.execute(select(MfHolding))).scalars().all()
    }
    seen: set[tuple[str, str]] = set()
    for s in statement.schemes:
        key = (s.folio, s.isin)
        if s.units <= 0 or key in seen:
            continue
        seen.add(key)
        row = existing.get(key)
        if row is None:
            row = MfHolding(folio=s.folio, isin=s.isin)
            db.add(row)
        row.amfi_code = s.amfi_code
        row.scheme = s.scheme
        row.amc = s.amc
        row.category = s.category
        row.rta = s.rta
        row.units = s.units
        row.cost = s.cost
        row.statement_date = statement.period_to
        apply_nav(row, s.nav, s.nav_date)

    stale = [k for k in existing if k not in seen]
    for folio, isin in stale:
        await db.execute(
            delete(MfHolding).where(MfHolding.folio == folio, MfHolding.isin == isin)
        )

    known = set((await db.execute(select(MfTransaction.dedupe_key))).scalars().all())
    added = 0
    for s in statement.schemes:
        await db.merge(
            MfScheme(isin=s.isin, scheme=s.scheme, amc=s.amc, category=s.category,
                     amfi_code=s.amfi_code)
        )
        # Two identical SIPs on one day are both real; number repeats within the
        # statement so re-imports still dedupe but genuine twins are kept.
        occurrences: dict[str, int] = defaultdict(int)
        for t in s.transactions:
            base = "|".join(
                str(v) for v in (s.folio, s.isin, t.txn_date, t.txn_type, t.units, t.amount)
            )
            dedupe = f"{base}#{occurrences[base]}"
            occurrences[base] += 1
            if dedupe in known:
                continue
            known.add(dedupe)
            db.add(
                MfTransaction(
                    dedupe_key=dedupe,
                    folio=s.folio,
                    isin=s.isin,
                    scheme=s.scheme,
                    txn_date=t.txn_date,
                    txn_type=t.txn_type,
                    description=t.description,
                    amount=t.amount,
                    units=t.units,
                    nav=t.nav,
                )
            )
            added += 1
    await db.commit()
    log.info("cas_import.stored", schemes=len(seen), removed=len(stale), transactions=added)
    return len(seen)


def apply_nav(row: MfHolding, nav: Decimal | None, nav_date: date | None) -> None:
    """Move to a newer NAV, keeping the previous one for the day change."""
    if nav is None or nav_date is None:
        return
    if row.nav_date is not None and nav_date < row.nav_date:
        return
    if row.nav_date is not None and nav_date > row.nav_date:
        row.prev_nav = row.nav
    row.nav = nav
    row.nav_date = nav_date


async def import_pdf(db: AsyncSession, pdf: bytes, password: str) -> int:
    statement = await asyncio.to_thread(parse_cas, pdf, password)
    return await store_statement(db, statement)


def _dec(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value).replace(",", ""))
    except InvalidOperation:
        return None


def _date(value: object) -> date | None:
    if not value:
        return None
    text = str(value)
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None
