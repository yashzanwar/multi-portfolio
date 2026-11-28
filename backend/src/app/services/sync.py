"""Sync orchestration with per-account failure isolation.

One account failing must never abort the run or wipe other accounts' data.
Each account writes its own SyncRun; on failure the previous holdings survive
and are reported as stale.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.brokers.base import BrokerAdapter, BrokerHolding, BrokerPosition
from app.brokers.errors import AuthenticationExpiredError, BrokerError
from app.db.models import Account, HoldingRow, PositionRow, SyncRun
from app.logging import get_logger
from app.services.account_service import decrypt_session, resolve_security_id

log = get_logger(__name__)


@dataclass
class SyncOutcome:
    account_id: str
    account_name: str
    broker: str
    status: str  # "ok" | "auth_expired" | "error"
    holdings_count: int = 0
    error_code: str | None = None
    error_message: str | None = None


@dataclass
class SyncReport:
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    outcomes: list[SyncOutcome] = field(default_factory=list)

    @property
    def ok_accounts(self) -> int:
        return sum(1 for o in self.outcomes if o.status == "ok")

    @property
    def failed_accounts(self) -> int:
        return sum(1 for o in self.outcomes if o.status != "ok")


@dataclass
class FetchedPortfolio:
    holdings: list[BrokerHolding] = field(default_factory=list)
    positions: list[BrokerPosition] = field(default_factory=list)


async def _fetch_account(
    account: Account, adapter: BrokerAdapter
) -> tuple[SyncOutcome, FetchedPortfolio]:
    """Network phase only — no DB access, safe to run concurrently."""
    outcome = SyncOutcome(
        account_id=account.id, account_name=account.nickname, broker=account.broker, status="ok"
    )
    fetched = FetchedPortfolio()
    try:
        session = decrypt_session(account)
        async with adapter.create_client() as client:
            fetched.holdings = await adapter.fetch_holdings(session, client)
            fetched.positions = await adapter.fetch_positions(session, client)
        outcome.holdings_count = len(fetched.holdings)
    except AuthenticationExpiredError as exc:
        outcome.status = "auth_expired"
        outcome.error_code = exc.code
        outcome.error_message = exc.message
        log.warning("sync.auth_expired", account=account.nickname, broker=account.broker)
    except BrokerError as exc:
        outcome.status = "error"
        outcome.error_code = exc.code
        outcome.error_message = exc.message
        log.warning("sync.failed", account=account.nickname, error=exc.code)
    except Exception as exc:
        outcome.status = "error"
        outcome.error_code = "INTERNAL"
        outcome.error_message = "Sync failed unexpectedly."
        log.error("sync.internal_error", account=account.nickname, detail=str(exc)[:200])
    return outcome, fetched


async def _persist_account(
    account_id: str,
    broker: str,
    outcome: SyncOutcome,
    fetched: FetchedPortfolio,
    adapters: dict[str, BrokerAdapter],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Write phase — run sequentially; SQLite allows one writer at a time and
    serial writes make security find-or-create race-free."""
    async with session_factory() as db:
        account = await db.get(Account, account_id)
        if account is None:
            return
        run = SyncRun(account_id=account.id, status="running")
        db.add(run)

        if outcome.status == "ok":
            adapter = adapters[broker]
            await _replace_holdings(db, account, adapter, fetched.holdings, fetched.positions)
            account.status = "connected" if account.enabled else "disabled"
            account.last_sync_at = datetime.now(UTC)
            run.status = "ok"
            run.holdings_count = Decimal(outcome.holdings_count)
        else:
            # Failure keeps the previous holdings snapshot; only status changes.
            if account.enabled:
                account.status = "needs_reconnect" if outcome.status == "auth_expired" else "error"
            run.status = outcome.status
            run.error_code = outcome.error_code
            run.error_message = outcome.error_message

        run.finished_at = datetime.now(UTC)
        await db.commit()


async def sync_account(
    account: Account,
    adapter: BrokerAdapter,
    session_factory: async_sessionmaker[AsyncSession],
) -> SyncOutcome:
    """Sync one account. Failures are captured, never raised across accounts."""
    outcome, fetched = await _fetch_account(account, adapter)
    await _persist_account(
        account.id, account.broker, outcome, fetched, {account.broker: adapter}, session_factory
    )
    return outcome


async def _replace_holdings(
    db: AsyncSession,
    account: Account,
    adapter: BrokerAdapter,
    holdings: list[BrokerHolding],
    positions: list[BrokerPosition],
) -> None:
    """Replace an account's rows transactionally — failure keeps old data."""
    await db.execute(delete(HoldingRow).where(HoldingRow.account_id == account.id))
    await db.execute(delete(PositionRow).where(PositionRow.account_id == account.id))

    for bh in holdings:
        security_id = await resolve_security_id(db, adapter.broker, bh)
        db.add(
            HoldingRow(
                account_id=account.id,
                security_id=security_id,
                quantity=bh.quantity,
                average_cost=bh.average_cost,
                last_price=bh.last_price,
                prev_close=bh.prev_close,
            )
        )
    for bp in positions:
        security_id = await resolve_security_id(db, adapter.broker, bp)
        db.add(
            PositionRow(
                account_id=account.id,
                security_id=security_id,
                quantity=bp.quantity,
                average_price=bp.average_price,
                last_price=bp.last_price,
                prev_close=bp.prev_close,
                product=bp.product,
                realized_pnl=bp.realized_pnl,
            )
        )


async def sync_all(
    accounts: list[Account],
    adapters: dict[str, BrokerAdapter],
    session_factory: async_sessionmaker[AsyncSession],
) -> SyncReport:
    """Fetch all accounts concurrently, then persist sequentially.

    Network I/O is parallel (fast); writes are serialized because SQLite
    allows one writer and serial writes keep security resolution race-free.
    """
    enabled = [a for a in accounts if a.enabled]

    async def _one(account: Account) -> tuple[SyncOutcome, FetchedPortfolio]:
        adapter = adapters.get(account.broker)
        if adapter is None:
            return SyncOutcome(
                account_id=account.id,
                account_name=account.nickname,
                broker=account.broker,
                status="error",
                error_code="NO_ADAPTER",
                error_message=f"No adapter for broker {account.broker}.",
            ), FetchedPortfolio()
        return await _fetch_account(account, adapter)

    results = await asyncio.gather(*[_one(a) for a in enabled])

    report = SyncReport()
    for account, (outcome, fetched) in zip(enabled, results, strict=True):
        await _persist_account(
            account.id, account.broker, outcome, fetched, adapters, session_factory
        )
        report.outcomes.append(outcome)
    return report
