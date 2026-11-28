"""Seed realistic demo data (5 accounts, ~20 securities) for UI development.

Usage: .venv/bin/python scripts/seed_demo.py
Deletes and re-creates demo rows on each run.
"""

import asyncio
import sys
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.db.models import Account, HoldingRow, PortfolioSnapshot, SecurityRow

# (symbol, isin, company, sector, avg_cost, ltp, prev_close)
SECURITIES = [
    (
        "RELIANCE",
        "INE002A01018",
        "Reliance Industries Ltd.",
        "Energy",
        "1239.50",
        "1425.20",
        "1420.00",
    ),
    (
        "TCS",
        "INE467B01029",
        "Tata Consultancy Services Ltd.",
        "IT",
        "3100.00",
        "3890.45",
        "3875.10",
    ),
    ("HDFCBANK", "INE040A01034", "HDFC Bank Ltd.", "Banking", "1650.00", "1612.30", "1620.55"),
    ("INFY", "INE009A01021", "Infosys Ltd.", "IT", "1420.00", "1535.75", "1528.00"),
    ("ICICIBANK", "INE090A01021", "ICICI Bank Ltd.", "Banking", "950.00", "1105.40", "1098.20"),
    ("SBIN", "INE062A01020", "State Bank of India", "Banking", "580.00", "762.45", "766.40"),
    ("BHARTIARTL", "INE397D01024", "Bharti Airtel Ltd.", "Telecom", "890.00", "1180.60", "1175.00"),
    ("ITC", "INE154A01025", "ITC Ltd.", "FMCG", "410.00", "486.25", "483.90"),
    (
        "LT",
        "INE018A01030",
        "Larsen & Toubro Ltd.",
        "Infrastructure",
        "2850.00",
        "3420.10",
        "3405.00",
    ),
    (
        "HINDUNILVR",
        "INE030A01027",
        "Hindustan Unilever Ltd.",
        "FMCG",
        "2480.00",
        "2310.50",
        "2322.00",
    ),
    ("TATASTEEL", "INE081A01020", "Tata Steel Ltd.", "Metals", "111.87", "130.15", "129.60"),
    ("YESBANK", "INE528G01035", "Yes Bank Ltd.", "Banking", "18.75", "17.05", "17.05"),
    (
        "KOTAKBANK",
        "INE237A01028",
        "Kotak Mahindra Bank Ltd.",
        "Banking",
        "1780.00",
        "1905.30",
        "1898.00",
    ),
    ("AXISBANK", "INE238A01034", "Axis Bank Ltd.", "Banking", "980.00", "1120.85", "1115.40"),
    ("WIPRO", "INE075A01022", "Wipro Ltd.", "IT", "420.00", "465.10", "462.00"),
    ("TITAN", "INE280A01028", "Titan Company Ltd.", "Consumer", "3100.00", "3450.00", "3432.50"),
    (
        "SUNPHARMA",
        "INE044A01036",
        "Sun Pharmaceutical Ltd.",
        "Pharma",
        "1380.00",
        "1520.40",
        "1512.00",
    ),
    (
        "MARUTI",
        "INE585B01010",
        "Maruti Suzuki India Ltd.",
        "Auto",
        "10200.00",
        "11450.00",
        "11420.00",
    ),
    ("NTPC", "INE733E01010", "NTPC Ltd.", "Power", "310.00", "362.75", "360.10"),
    ("PARAGMILK", "INE883N01014", "Parag Milk Foods Ltd.", "FMCG", "150.00", "145.00", "144.00"),
]

# (broker, nickname, masked_id, status, allocations: [(sec_idx, qty)])
ACCOUNTS = [
    (
        "kite",
        "Personal",
        "****4821",
        "connected",
        [(0, 50), (1, 25), (2, 40), (3, 30), (4, 20), (12, 15)],
    ),
    ("kite", "Family", "****9932", "connected", [(0, 75), (1, 15), (5, 30), (6, 10), (13, 25)]),
    ("kite", "Long Term", "****2207", "needs_reconnect", [(0, 25), (7, 100), (8, 10), (15, 5)]),
    (
        "angel_one",
        "Trading",
        "****6104",
        "connected",
        [(0, 40), (9, 10), (10, 200), (16, 12), (18, 50), (19, 2)],
    ),
    ("upstox", "Long Term", "****7758", "connected", [(0, 60), (11, 36), (14, 40), (17, 8)]),
]


async def main() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///./portfolio.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as db:
        for model in (HoldingRow, Account, SecurityRow, PortfolioSnapshot):
            await db.execute(delete(model))

        sec_ids: list[str] = []
        for symbol, isin, company, sector, avg, ltp, close in SECURITIES:
            sec = SecurityRow(
                isin=isin,
                tradingsymbol=symbol,
                exchange="NSE",
                instrument_type="EQUITY",
                company_name=company,
                sector=sector,
            )
            db.add(sec)
            await db.flush()
            sec_ids.append(sec.id)

        for broker, nickname, masked, status, allocations in ACCOUNTS:
            acct = Account(
                broker=broker,
                nickname=nickname,
                masked_account_id=masked,
                status=status,
                last_sync_at=datetime.now(UTC) - timedelta(minutes=2)
                if status == "connected"
                else datetime.now(UTC) - timedelta(minutes=14),
            )
            db.add(acct)
            await db.flush()
            for sec_idx, qty in allocations:
                _, _, _, _, avg, ltp, close = SECURITIES[sec_idx]
                db.add(
                    HoldingRow(
                        account_id=acct.id,
                        security_id=sec_ids[sec_idx],
                        quantity=Decimal(qty),
                        average_cost=Decimal(avg),
                        last_price=Decimal(ltp),
                        prev_close=Decimal(close),
                    )
                )

        # 30 days of snapshot history so the performance chart renders.
        base_value = Decimal("3650000")
        today = date.today()
        for i in range(30, 0, -1):
            day = today - timedelta(days=i)
            drift = Decimal(30 - i) * Decimal("4200")
            value = base_value + drift
            invested = Decimal("3600000")
            db.add(
                PortfolioSnapshot(
                    captured_on=day,
                    invested_value=invested,
                    current_value=value,
                    unrealized_pnl=value - invested,
                )
            )

        await db.commit()
        count = (await db.execute(select(HoldingRow))).scalars().all()
        print(
            f"Seeded {len(ACCOUNTS)} accounts, {len(SECURITIES)} securities, {len(count)} holding rows, 30 snapshots."
        )

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
