"""Append-only recording of pair quotes (gzip CSV, one file per IST day).

These recordings are the high-fidelity backtest source: real bid/ask and
depth for stock and futures captured at the same moment.
"""

import asyncio
import csv
import gzip
from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from app.algo.models import ArbPair, Quote
from app.config import PROJECT_ROOT

DATA_DIR = PROJECT_ROOT / "backend" / "data" / "algo"
RECORDINGS_DIR = DATA_DIR / "recordings"

COLUMNS = [
    "ts",
    "symbol",
    "expiry",
    "lot",
    "spot_bid",
    "spot_ask",
    "spot_bid_qty",
    "spot_ask_qty",
    "fut_bid",
    "fut_ask",
    "fut_bid_qty",
    "fut_ask_qty",
]

Row = tuple[ArbPair, Quote, Quote]


def recording_path(day: date, root: Path = RECORDINGS_DIR) -> Path:
    return root / f"{day.isoformat()}.csv.gz"


def _write(path: Path, at: datetime, rows: list[Row]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with gzip.open(path, "at", newline="") as fh:
        writer = csv.writer(fh)
        if new:
            writer.writerow(COLUMNS)
        ts = at.isoformat()
        for pair, spot, fut in rows:
            writer.writerow(
                [
                    ts,
                    pair.symbol,
                    pair.expiry.isoformat(),
                    pair.lot_size,
                    spot.bid,
                    spot.ask,
                    spot.bid_qty,
                    spot.ask_qty,
                    fut.bid,
                    fut.ask,
                    fut.bid_qty,
                    fut.ask_qty,
                ]
            )


async def record(at: datetime, rows: list[Row], root: Path = RECORDINGS_DIR) -> None:
    if rows:
        await asyncio.to_thread(_write, recording_path(at.date(), root), at, rows)


def read_recording(path: Path) -> Iterator[tuple[datetime, Row]]:
    with gzip.open(path, "rt", newline="") as fh:
        for rec in csv.DictReader(fh):
            symbol = rec["symbol"]
            expiry = date.fromisoformat(rec["expiry"])
            pair = ArbPair(
                symbol=symbol,
                expiry=expiry,
                lot_size=int(rec["lot"]),
                spot_token=f"S:{symbol}",
                spot_symbol=f"{symbol}-EQ",
                fut_token=f"F:{symbol}:{expiry.isoformat()}",
                fut_symbol=f"{symbol}{expiry:%y%b}FUT".upper(),
            )
            spot = Quote(
                _dec(rec["spot_bid"]), _dec(rec["spot_ask"]), int(rec["spot_bid_qty"] or 0),
                int(rec["spot_ask_qty"] or 0),
            )
            fut = Quote(
                _dec(rec["fut_bid"]), _dec(rec["fut_ask"]), int(rec["fut_bid_qty"] or 0),
                int(rec["fut_ask_qty"] or 0),
            )
            yield datetime.fromisoformat(rec["ts"]), (pair, spot, fut)


def _dec(value: str) -> Decimal:
    return Decimal(value or "0")


def available_recording_days(root: Path = RECORDINGS_DIR) -> list[date]:
    if not root.is_dir():
        return []
    days = []
    for path in root.glob("*.csv.gz"):
        try:
            days.append(date.fromisoformat(path.name.removesuffix(".csv.gz")))
        except ValueError:
            continue
    return sorted(days)
