"""Realised gains per financial year: fetch from brokers, cache, and aggregate."""

import asyncio
import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.api.deps import AppState
from app.brokers.angel_web import fetch_angel_realised
from app.brokers.errors import BrokerError
from app.brokers.upstox import UpstoxAdapter
from app.brokers.zerodha_console import fetch_zerodha_realised
from app.db.models import (
    Account,
    BrokerCredential,
    BrokerLoginCredential,
    MfScheme,
    MfSyncRun,
    MfTransaction,
    RealisedSnapshot,
)
from app.logging import get_logger
from app.mf.analytics import display_name, realised_lots
from app.portfolio.realised import CATEGORIES, FinancialYear, RealisedReport, RealisedTrade
from app.security.secrets import decrypt
from app.services.account_service import decrypt_session
from app.services.integrations import gmail_reader

log = get_logger(__name__)

UNSUPPORTED: dict[str, str] = {
    "groww": "Groww's API does not provide realised P&L.",
}

_refreshing: set[int] = set()
_tasks: set[asyncio.Task[None]] = set()


def is_refreshing(fy: FinancialYear) -> bool:
    return fy.start in _refreshing


def start_refresh(
    state: AppState, fy: FinancialYear, account_ids: set[str] | None = None
) -> bool:
    """Kick off a background refresh (all accounts, or only `account_ids`).
    Returns False if one is already running."""
    if fy.start in _refreshing:
        return False
    _refreshing.add(fy.start)
    task = asyncio.create_task(_refresh(state, fy, account_ids))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return True


async def _refresh(state: AppState, fy: FinancialYear, account_ids: set[str] | None) -> None:
    try:
        async with state.session_factory() as db:
            accounts = (
                await db.execute(select(Account).where(Account.enabled.is_(True)))
            ).scalars().all()
        for account in accounts:
            if account.broker in UNSUPPORTED:
                continue
            if account_ids is not None and account.id not in account_ids:
                continue
            try:
                report = await fetch_account_realised(state, account, fy)
                await _store(state, account.id, fy, report=report)
                log.info("realised.fetched", broker=account.broker,
                         account=account.masked_account_id, trades=len(report.trades))
            except Exception as exc:
                message = getattr(exc, "message", None) or "Could not fetch realised P&L."
                await _store(state, account.id, fy, error=message)
                log.warning("realised.failed", broker=account.broker,
                            account=account.masked_account_id, detail=str(exc)[:200])
    finally:
        _refreshing.discard(fy.start)


IST = ZoneInfo("Asia/Kolkata")
DAILY_AFTER = time(7, 0)  # brokers finish overnight P&L processing by then
RETRY_FAILED_AFTER = timedelta(hours=2)


def accounts_due(
    accounts: list[Account],
    snapshots: dict[str, RealisedSnapshot],
    now: datetime,
) -> set[str]:
    """Accounts whose current-FY realised P&L should be auto-refreshed now:
    weekdays after 07:00 IST, not yet refreshed today (failures retry after 2h),
    and - for API-token brokers - only once today's login has happened."""
    local = now.astimezone(IST)
    if local.weekday() >= 5 or local.time() < DAILY_AFTER:
        return set()
    today_start = datetime.combine(local.date(), DAILY_AFTER, IST)
    due: set[str] = set()
    for account in accounts:
        if not account.enabled or account.broker in UNSUPPORTED:
            continue
        if account.broker == "upstox" and (
            account.token_expires_at is None
            or account.token_expires_at.replace(tzinfo=UTC) <= now
        ):
            continue  # wait for the auto-login to renew the session
        snap = snapshots.get(account.id)
        last = snap.fetched_at.replace(tzinfo=UTC) if snap and snap.fetched_at else None
        if last is None or last < today_start:
            due.add(account.id)
        elif snap is not None and snap.status == "error" and now - last >= RETRY_FAILED_AFTER:
            due.add(account.id)
    return due


async def daily_refresh(state: AppState) -> None:
    """Scheduled every few minutes; refreshes whatever is due (catches up after sleep)."""
    fy = FinancialYear.containing(datetime.now(IST).date())
    if is_refreshing(fy):
        return
    async with state.session_factory() as db:
        accounts = list((await db.execute(select(Account))).scalars().all())
        snapshots = {
            s.account_id: s
            for s in (
                await db.execute(
                    select(RealisedSnapshot).where(RealisedSnapshot.fy_start == fy.start)
                )
            ).scalars()
        }
    due = accounts_due(accounts, snapshots, datetime.now(UTC))
    if due:
        log.info("realised.daily_refresh", fy=fy.label, accounts=len(due))
        start_refresh(state, fy, due)


async def fetch_account_realised(
    state: AppState, account: Account, fy: FinancialYear
) -> RealisedReport:
    if account.broker == "kite":
        async with state.session_factory() as db:
            creds = await db.get(BrokerLoginCredential, account.id)
        if creds is None:
            raise BrokerError("Set up Daily auto-login for this account first.", broker="kite")
        return await fetch_zerodha_realised(
            decrypt(creds.user_id_encrypted),
            decrypt(creds.password_encrypted),
            decrypt(creds.totp_secret_encrypted),
            fy,
        )
    if account.broker == "upstox":
        adapter = state.account_adapters.get(account.id) or state.adapters.get("upstox")
        if not isinstance(adapter, UpstoxAdapter):
            raise BrokerError("Upstox API app is not configured.", broker="upstox")
        return await adapter.fetch_realised(decrypt_session(account), fy)
    if account.broker == "angel_one":
        gmail = await gmail_reader(state)
        if gmail is None:
            raise BrokerError(
                "Connect Gmail in Settings so the Angel One OTP can be read.", broker="angel_one"
            )
        async with state.session_factory() as db:
            cred = await db.get(BrokerCredential, account.id)
        if cred is None:
            raise BrokerError("Angel One credentials are missing.", broker="angel_one")
        angel = json.loads(decrypt(cred.api_secret_encrypted))
        return await fetch_angel_realised(angel["client_code"], angel["pin"], gmail, fy)
    raise BrokerError(UNSUPPORTED.get(account.broker, "Not supported."), broker=account.broker)


async def _store(
    state: AppState,
    account_id: str,
    fy: FinancialYear,
    *,
    report: RealisedReport | None = None,
    error: str | None = None,
) -> None:
    async with state.session_factory() as db:
        row = await db.get(RealisedSnapshot, (account_id, fy.start))
        if row is None:
            row = RealisedSnapshot(account_id=account_id, fy_start=fy.start)
            db.add(row)
        if report is not None:
            row.status, row.error, row.payload = "ok", None, _dump(report)
        else:
            # Keep the last good data; just record the failure.
            row.status, row.error = "error", error
        row.fetched_at = datetime.now(UTC)
        await db.commit()


def _dump(report: RealisedReport) -> str:
    return json.dumps(
        {
            "charges": str(report.charges) if report.charges is not None else None,
            "trades": [
                {
                    "symbol": t.symbol,
                    "isin": t.isin,
                    "category": t.category,
                    "entry_date": t.entry_date.isoformat() if t.entry_date else None,
                    "exit_date": t.exit_date.isoformat() if t.exit_date else None,
                    "quantity": str(t.quantity),
                    "buy_value": str(t.buy_value),
                    "sell_value": str(t.sell_value),
                    "profit": str(t.profit),
                }
                for t in report.trades
            ],
        }
    )


def _load(payload: str) -> RealisedReport:
    data = json.loads(payload)
    return RealisedReport(
        charges=Decimal(data["charges"]) if data.get("charges") is not None else None,
        trades=[
            RealisedTrade(
                symbol=t["symbol"],
                isin=t.get("isin"),
                category=t["category"],
                entry_date=date.fromisoformat(t["entry_date"]) if t.get("entry_date") else None,
                exit_date=date.fromisoformat(t["exit_date"]) if t.get("exit_date") else None,
                quantity=Decimal(t["quantity"]),
                buy_value=Decimal(t["buy_value"]),
                sell_value=Decimal(t["sell_value"]),
                profit=Decimal(t["profit"]),
            )
            for t in data.get("trades") or []
        ],
    )


@dataclass
class StockRow:
    account_id: str
    account_name: str
    broker: str
    symbol: str
    isin: str | None
    category: str
    quantity: Decimal = Decimal("0")
    buy_value: Decimal = Decimal("0")
    sell_value: Decimal = Decimal("0")
    profit: Decimal = Decimal("0")
    trades: int = 0
    first_entry: date | None = None
    last_exit: date | None = None


@dataclass
class AccountRealised:
    account_id: str
    account_name: str
    broker: str
    status: str  # ok | error | not_fetched | unsupported
    error: str | None
    fetched_at: datetime | None
    summary: dict[str, Decimal] | None
    charges: Decimal | None


@dataclass
class RealisedView:
    fy: FinancialYear
    accounts: list[AccountRealised] = field(default_factory=list)
    stocks: list[StockRow] = field(default_factory=list)
    totals: dict[str, Decimal] = field(default_factory=dict)
    charges: Decimal = Decimal("0")


async def build_view(state: AppState, fy: FinancialYear) -> RealisedView:
    async with state.session_factory() as db:
        accounts = (
            await db.execute(
                select(Account).where(Account.enabled.is_(True)).order_by(Account.created_at)
            )
        ).scalars().all()
        snapshots = {
            s.account_id: s
            for s in (
                await db.execute(
                    select(RealisedSnapshot).where(RealisedSnapshot.fy_start == fy.start)
                )
            ).scalars()
        }

    view = RealisedView(fy=fy, totals={c: Decimal("0") for c in (*CATEGORIES, "total")})
    for account in accounts:
        name = account.nickname
        snap = snapshots.get(account.id)
        if account.broker in UNSUPPORTED:
            view.accounts.append(AccountRealised(account.id, name, account.broker, "unsupported",
                                                 UNSUPPORTED[account.broker], None, None, None))
            continue
        report = _load(snap.payload) if snap and snap.payload else None
        status = snap.status if snap else "not_fetched"
        summary = report.summary() if report else None
        view.accounts.append(
            AccountRealised(
                account.id, name, account.broker, status,
                snap.error if snap else None,
                snap.fetched_at if snap else None,
                summary,
                report.charges if report else None,
            )
        )
        if report is None or summary is None:
            continue
        for key, value in summary.items():
            view.totals[key] += value
        view.charges += report.charges or Decimal("0")
        grouped: dict[tuple[str, str], StockRow] = {}
        for trade in report.trades:
            # F&O contracts share placeholder ISINs at some brokers; key them by contract.
            ident = trade.symbol if trade.category == "fno" else (trade.isin or trade.symbol)
            group_key = (ident, trade.category)
            row = grouped.get(group_key) or StockRow(
                account.id, name, account.broker, trade.symbol, trade.isin, trade.category
            )
            grouped[group_key] = row
            row.quantity += trade.quantity
            row.buy_value += trade.buy_value
            row.sell_value += trade.sell_value
            row.profit += trade.profit
            row.trades += 1
            if trade.entry_date and (row.first_entry is None or trade.entry_date < row.first_entry):
                row.first_entry = trade.entry_date
            if trade.exit_date and (row.last_exit is None or trade.exit_date > row.last_exit):
                row.last_exit = trade.exit_date
        view.stocks.extend(grouped.values())
    await _add_mutual_funds(state, view)
    view.stocks.sort(key=lambda r: r.last_exit or date.min, reverse=True)
    return view


MF_ACCOUNT_ID = "mutual_funds"


async def _add_mutual_funds(state: AppState, view: RealisedView) -> None:
    """MF realised gains come from FIFO over the imported CAS transactions."""
    async with state.session_factory() as db:
        txns = list((await db.execute(select(MfTransaction))).scalars().all())
        fund_types = {
            s.isin: s.category for s in (await db.execute(select(MfScheme))).scalars()
        }
        synced = (
            await db.execute(
                select(func.max(MfSyncRun.finished_at)).where(MfSyncRun.status == "ok")
            )
        ).scalar_one_or_none()
    if not txns:
        return
    lots, incomplete = realised_lots(txns, fund_types)
    fy = view.fy
    lots = [lot for lot in lots if fy.first_day <= lot.sell_date <= fy.last_day]
    summary = {c: Decimal("0") for c in (*CATEGORIES, "total")}
    grouped: dict[tuple[str, str], StockRow] = {}
    for lot in lots:
        summary[lot.category] += lot.profit
        summary["total"] += lot.profit
        key = (lot.isin, lot.category)
        row = grouped.get(key) or StockRow(
            MF_ACCOUNT_ID, "Mutual Funds", "mf", display_name(lot.scheme)[0], lot.isin,
            lot.category,
        )
        grouped[key] = row
        row.quantity += lot.units
        row.buy_value += lot.cost
        row.sell_value += lot.proceeds
        row.profit += lot.profit
        row.trades += 1
        if row.first_entry is None or lot.buy_date < row.first_entry:
            row.first_entry = lot.buy_date
        if row.last_exit is None or lot.sell_date > row.last_exit:
            row.last_exit = lot.sell_date
    error = (
        f"{len(incomplete)} fund(s) sold units bought before the imported history; "
        "their gains are left out."
        if incomplete
        else None
    )
    view.accounts.append(
        AccountRealised(MF_ACCOUNT_ID, "Mutual Funds", "mf", "ok", error, synced, summary, None)
    )
    for category, value in summary.items():
        view.totals[category] += value
    view.stocks.extend(grouped.values())


def available_years(today: date, count: int = 6) -> list[FinancialYear]:
    current = FinancialYear.containing(today)
    return [FinancialYear(current.start - i) for i in range(count)]
