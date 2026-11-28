"""NSE market events that make an arbitrage untradable or unreliable:

- F&O ban list: securities above 95% of the market-wide position limit.
  No new futures positions are allowed, so the basis is not arbitrageable.
- Corporate actions (dividend, split, bonus, rights, demerger, ...): futures
  pricing and contract terms change around the ex-date, so pairs with an
  ex-date before expiry are skipped.

Both sources are cached on disk so backtests are repeatable.
"""

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx

from app.algo.recorder import DATA_DIR
from app.brokers.base import system_ssl_context
from app.logging import get_logger

log = get_logger(__name__)

EVENTS_DIR = DATA_DIR / "events"
BAN_URL = "https://nsearchives.nseindia.com/archives/fo/sec_ban/fo_secban_{d}.csv"
NSE_HOME = "https://www.nseindia.com/"
CORP_ACTIONS_URL = "https://www.nseindia.com/api/corporates-corporateActions"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
}


@dataclass(frozen=True)
class CorporateAction:
    symbol: str
    ex_date: date
    subject: str


@dataclass
class MarketFlags:
    """Per-day view used by the strategy. `banned is None` means unknown."""

    banned: frozenset[str] | None = frozenset()
    actions: dict[str, list[CorporateAction]] = field(default_factory=dict)

    def action_before(self, symbol: str, start: date, end: date) -> CorporateAction | None:
        for action in self.actions.get(symbol, []):
            if start <= action.ex_date <= end:
                return action
        return None


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers=_HEADERS, timeout=30, verify=system_ssl_context(), follow_redirects=True
    )


# ---------------- F&O ban list ----------------


def parse_ban_file(text: str) -> frozenset[str]:
    symbols = set()
    for line in text.splitlines()[1:]:
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2 and parts[1]:
            symbols.add(parts[1].upper())
    return frozenset(symbols)


async def ban_list(day: date, root: Path = EVENTS_DIR) -> frozenset[str] | None:
    """Securities in ban for `day`. None if NSE has not published it."""
    path = root / "ban" / f"{day:%Y%m%d}.csv"
    if path.exists():
        return parse_ban_file(path.read_text())
    async with _client() as client:
        try:
            resp = await client.get(BAN_URL.format(d=f"{day:%d%m%Y}"))
        except httpx.HTTPError as exc:
            log.warning("events.ban_fetch_failed", day=day.isoformat(), detail=str(exc)[:120])
            return None
    if resp.status_code != 200 or not resp.text.startswith("Securities in Ban"):
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(resp.text)
    return parse_ban_file(resp.text)


# ---------------- Corporate actions ----------------


def _month_chunks(start: date, end: date) -> Iterable[tuple[date, date]]:
    cur = start.replace(day=1)
    while cur <= end:
        nxt = (cur + timedelta(days=32)).replace(day=1)
        yield cur, nxt - timedelta(days=1)
        cur = nxt


def parse_actions(rows: Iterable[dict[str, object]]) -> list[CorporateAction]:
    out = []
    for row in rows:
        if str(row.get("series") or "EQ") != "EQ":
            continue
        try:
            ex = datetime.strptime(str(row.get("exDate")), "%d-%b-%Y").date()
        except ValueError:
            continue
        symbol = str(row.get("symbol") or "").upper()
        if symbol:
            out.append(CorporateAction(symbol, ex, str(row.get("subject") or "")))
    return out


async def corporate_actions(
    start: date, end: date, root: Path = EVENTS_DIR, *, refresh_recent: bool = False
) -> dict[str, list[CorporateAction]]:
    """Ex-dates in [start, end], grouped by symbol. Past months are cached;
    current/future months are refetched when `refresh_recent` is set."""
    today = date.today()
    rows: list[dict[str, object]] = []
    async with _client() as client:
        primed = False
        for lo, hi in _month_chunks(start, end):
            path = root / "corporate_actions" / f"{lo:%Y%m}.json"
            stale = refresh_recent and hi >= today
            if path.exists() and not stale:
                rows.extend(json.loads(path.read_text()))
                continue
            if not primed:
                await client.get(NSE_HOME)  # sets the cookies the API requires
                primed = True
            resp = await client.get(
                CORP_ACTIONS_URL,
                params={
                    "index": "equities",
                    "from_date": f"{lo:%d-%m-%Y}",
                    "to_date": f"{hi:%d-%m-%Y}",
                },
                headers={"Referer": "https://www.nseindia.com/companies-listing/corporate-filings-actions"},
            )
            if resp.status_code != 200:
                raise RuntimeError(f"NSE corporate actions unavailable ({resp.status_code}).")
            data = resp.json()
            if not isinstance(data, list):
                raise RuntimeError("NSE corporate actions returned an unexpected payload.")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data))
            rows.extend(data)
    grouped: dict[str, list[CorporateAction]] = {}
    for action in parse_actions(rows):
        if start <= action.ex_date <= end:
            grouped.setdefault(action.symbol, []).append(action)
    for actions in grouped.values():
        actions.sort(key=lambda a: a.ex_date)
    return grouped
