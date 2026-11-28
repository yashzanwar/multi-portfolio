"""NSE daily bhavcopy (UDiFF format, available from July 2024) as a
backtest source. Closing prices are not truly simultaneous, so a synthetic
spread is applied around each close to stay conservative."""

import asyncio
import csv
import io
import zipfile
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import httpx

from app.algo.models import ArbPair, Quote
from app.algo.recorder import DATA_DIR
from app.brokers.base import system_ssl_context
from app.logging import get_logger

log = get_logger(__name__)

BHAV_DIR = DATA_DIR / "bhavcopy"
UDIFF_START = date(2024, 7, 8)
_URLS = {
    "cm": "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{d}_F_0000.csv.zip",
    "fo": "https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{d}_F_0000.csv.zip",
}
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "*/*",
}
MISSING = b"MISSING"


def _cache_path(kind: str, day: date, root: Path) -> Path:
    return root / kind / f"{day:%Y%m%d}.csv.zip"


async def download_range(start: date, end: date, root: Path = BHAV_DIR) -> list[date]:
    """Fetch and cache CM + FO bhavcopies. Returns trading days with both files."""
    start = max(start, UDIFF_START)
    days: list[date] = []
    async with httpx.AsyncClient(
        headers=_HEADERS, timeout=30, verify=system_ssl_context(), follow_redirects=True
    ) as client:
        day = start
        while day <= end:
            if day.weekday() < 5:
                ok = True
                for kind in ("cm", "fo"):
                    ok = await _fetch(client, kind, day, root) and ok
                if ok:
                    days.append(day)
            day += timedelta(days=1)
    return days


async def _fetch(client: httpx.AsyncClient, kind: str, day: date, root: Path) -> bool:
    path = _cache_path(kind, day, root)
    if path.exists():
        return path.read_bytes()[:7] != MISSING
    path.parent.mkdir(parents=True, exist_ok=True)
    url = _URLS[kind].format(d=f"{day:%Y%m%d}")
    for attempt in range(3):
        try:
            resp = await client.get(url)
        except httpx.HTTPError as exc:
            log.warning("bhavcopy.fetch_error", day=day.isoformat(), detail=str(exc)[:120])
            await asyncio.sleep(1 + attempt)
            continue
        if resp.status_code == 404:
            path.write_bytes(MISSING)  # holiday
            return False
        if resp.status_code == 200 and resp.content[:2] == b"PK":
            path.write_bytes(resp.content)
            return True
        await asyncio.sleep(1 + attempt)
    return False


def _rows(path: Path) -> Iterator[dict[str, str]]:
    with zipfile.ZipFile(path) as zf:
        name = zf.namelist()[0]
        with zf.open(name) as fh:
            yield from csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8"))


def _quote(close: Decimal, half_spread_pct: Decimal) -> Quote:
    half = close * half_spread_pct / 100
    return Quote(bid=close - half, ask=close + half, ltp=close)


def load_day(
    day: date, half_spread_pct: Decimal, root: Path = BHAV_DIR
) -> tuple[list[tuple[ArbPair, Quote, Quote]], Decimal | None]:
    """Returns pair quotes and the NIFTY near-month futures close (benchmark)."""
    spot_close: dict[str, Decimal] = {}
    for row in _rows(_cache_path("cm", day, root)):
        if row.get("FinInstrmTp") == "STK" and row.get("SctySrs") == "EQ":
            spot_close[row["TckrSymb"]] = Decimal(row["ClsPric"])

    rows: list[tuple[ArbPair, Quote, Quote]] = []
    nifty: tuple[date, Decimal] | None = None
    for row in _rows(_cache_path("fo", day, root)):
        kind = row.get("FinInstrmTp")
        expiry = date.fromisoformat(row["XpryDt"][:10])
        close = Decimal(row["ClsPric"])
        if kind == "IDF" and row.get("TckrSymb") == "NIFTY":
            if nifty is None or expiry < nifty[0]:
                nifty = (expiry, close)
            continue
        if kind != "STF":
            continue
        symbol = row["TckrSymb"]
        spot = spot_close.get(symbol)
        lot = int(Decimal(row.get("NewBrdLotQty") or "0"))
        if spot is None or lot <= 0 or close <= 0 or int(row.get("TtlTradgVol") or 0) == 0:
            continue
        pair = ArbPair(
            symbol=symbol,
            expiry=expiry,
            lot_size=lot,
            spot_token=f"S:{symbol}",
            spot_symbol=f"{symbol}-EQ",
            fut_token=f"F:{symbol}:{expiry.isoformat()}",
            fut_symbol=f"{symbol}{expiry:%y%b}FUT".upper(),
        )
        rows.append((pair, _quote(spot, half_spread_pct), _quote(close, half_spread_pct)))
    return rows, nifty[1] if nifty else None


CLOSE_TIME = time(15, 30)


def frames(
    days: list[date], half_spread_pct: Decimal, root: Path = BHAV_DIR
) -> Iterator[tuple[datetime, list[tuple[ArbPair, Quote, Quote]], Decimal | None]]:
    for day in days:
        rows, nifty = load_day(day, half_spread_pct, root)
        yield datetime.combine(day, CLOSE_TIME), rows, nifty
