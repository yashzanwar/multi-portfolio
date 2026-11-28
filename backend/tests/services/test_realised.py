"""Realised gains: Zerodha Console Excel parsing, Upstox classification, API view."""

import io
import json
from datetime import UTC, date, datetime
from decimal import Decimal

import openpyxl

from app.api import deps
from app.brokers.upstox import _realised_trade
from app.brokers.zerodha_console import parse_taxpnl_xlsx
from app.db.models import Account, RealisedSnapshot
from app.portfolio.realised import FinancialYear
from tests.api.test_api import seeded_client  # noqa: F401 - fixture

HEADER = ["Symbol", "ISIN", "Entry Date", "Exit Date", "Quantity", "Buy Value",
          "Sell Value", "Profit", "Period of Holding"]


def _console_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Tradewise Exits from 2026-04-01"
    rows = [
        ["Client ID", "XX0000"],
        ["Tradewise Exits from 2026-04-01 to 2026-11-12"],
        ["Equity - Intraday"], HEADER,
        ["Equity - Short Term"], HEADER,
        ["SBIFUNDS", "INE640G01020", "2026-07-20", "2026-08-04", 344.0, 197456.0, 199520.0,
         2064.0, 15],
        ["SBIFUNDS", "INE640G01020", "2026-07-20", "2026-09-23", 56.0, 32144.0, 30710.4,
         -1433.6, 65],
        ["BONFIG#", "INE28SO01013", "2026-10-22", "2026-10-27", 350.0, 205100.0, 219100.0,
         14000.0, 5],
        ["Equity - Long Term"], HEADER,
        ["INFY", "INE009A01021", "2024-01-02", "2026-06-01", 10.0, 15000.0, 18000.0, 3000.0, 880],
        ["F&O"], ["Symbol", "Entry Date", "Exit Date", "Quantity", "Buy Value", "Sell Value",
                  "Profit"],
    ]
    for row in rows:
        ws.append(row)
    wb.create_sheet("Equity and Non Equity")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_parse_console_tradewise_excel() -> None:
    report = parse_taxpnl_xlsx(_console_xlsx())

    assert len(report.trades) == 4
    bonfig = next(t for t in report.trades if t.symbol == "BONFIG")
    assert bonfig.category == "short_term"
    assert bonfig.entry_date == date(2026, 10, 22)
    assert bonfig.profit == Decimal("14000.0")
    summary = report.summary()
    assert summary["short_term"] == Decimal("14630.4")
    assert summary["long_term"] == Decimal("3000.0")
    assert summary["intraday"] == 0
    assert summary["total"] == Decimal("17630.4")


def test_upstox_trade_classification() -> None:
    def row(buy: str, sell: str) -> dict[str, object]:
        return {"scrip_name": "X", "isin": "I", "quantity": 1, "buy_date": buy,
                "sell_date": sell, "buy_amount": 100, "sell_amount": 130}

    assert _realised_trade("EQ", row("01-05-2026", "01-05-2026")).category == "intraday"
    assert _realised_trade("EQ", row("01-05-2025", "01-05-2026")).category == "short_term"
    assert _realised_trade("EQ", row("12-05-2021", "23-04-2026")).category == "long_term"
    assert _realised_trade("FO", row("01-05-2026", "02-05-2026")).category == "fno"
    assert _realised_trade("EQ", row("01-05-2026", "02-05-2026")).profit == Decimal("30")


def test_parse_angel_pnl_uses_gross_lot_profit_and_classifies() -> None:
    from app.brokers.angel_web import parse_angel_pnl

    def lot(buy: str, sell: str, qty: int, bv: float, sv: float, profit: float, ch: float):
        return {"buy_date": f"{buy}T00:00:00Z", "sell_date": f"{sell}T00:00:00Z",
                "quantity": qty, "buy_value": bv, "sell_value": sv, "profit": profit,
                "charges": ch}

    payload = {"response": {"realised_profit": [
        # short_term on the row is net of charges (105608.41); we use lot gross profit
        {"trading_symbol": "PIRAMALFIN", "isin": "INE202B01038", "trade_type": "DEL",
         "segment": "EQUITY", "short_term": 105608.41, "long_term": 0,
         "profit": [lot("2025-09-23", "2025-11-20", 185, 202196.6, 308459.49, 106262.89,
                        654.48)]},
        {"trading_symbol": "WELCORP", "isin": "INE191B01025", "trade_type": "DEL",
         "segment": "EQUITY", "profit": [lot("2024-01-10", "2026-06-01", 250, 100000, 300500,
                                             200500, 431.84)]},
        {"trading_symbol": "SBIN", "isin": "INE062A01020", "trade_type": "TRD",
         "segment": "EQUITY", "profit": [lot("2026-06-01", "2026-06-01", 1, 800, 790, -10, 1)]},
        {"trading_symbol": "HDFCBANK FUTSTK 2026-11-23 0.0000", "isin": "",
         "trade_type": "TRD", "segment": "FNO",
         "profit": [lot("2026-11-01", "2026-11-05", 650, 500000, 558500, 58500, 336.5)]},
    ]}}

    report = parse_angel_pnl(payload)

    by_symbol = {t.symbol: t for t in report.trades}
    assert by_symbol["PIRAMALFIN"].category == "short_term"
    assert by_symbol["PIRAMALFIN"].profit == Decimal("106262.89")
    assert by_symbol["WELCORP"].category == "long_term"
    assert by_symbol["SBIN"].category == "intraday"
    assert by_symbol["HDFCBANK FUT 23 Nov 26"].category == "fno"
    assert by_symbol["HDFCBANK FUT 23 Nov 26"].isin is None
    assert report.charges == Decimal("1423.82")


def test_angel_contract_names() -> None:
    from app.brokers.angel_web import _contract_name

    assert _contract_name("COALINDIA OPTSTK 2026-09-29 PE 400.0000") == "COALINDIA 400 PE 29 Sep 26"
    assert _contract_name("NIFTY OPTIDX 2026-11-27 CE 25050.5000") == "NIFTY 25050.5 CE 27 Nov 26"
    assert _contract_name("GVT&D FUTSTK 2026-10-27 0.0000") == "GVT&D FUT 27 Oct 26"
    assert _contract_name("JPL") == "JPL"


def test_extract_otp_from_angel_subject_and_body() -> None:
    from app.services.gmail_otp import extract_otp

    assert extract_otp("OTP for Login - 154696\nDear customer") == "154696"
    assert extract_otp("Your one time password is 482913. Valid 5 min. Ref 2026") == "482913"
    assert extract_otp("Hello, use 771234 to continue") == "771234"
    assert extract_otp("No code here") is None


def test_daily_refresh_due_rules() -> None:
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    from app.services.realised import accounts_due

    ist = ZoneInfo("Asia/Kolkata")

    def at(day: int, hour: int, minute: int = 0) -> datetime:
        return datetime(2026, 11, day, hour, minute, tzinfo=ist).astimezone(UTC)

    def account(id_: str, broker: str = "kite", expires: datetime | None = None) -> Account:
        return Account(id=id_, broker=broker, nickname=id_, masked_account_id="",
                       enabled=True, token_expires_at=expires)

    def snap(id_: str, fetched: datetime, status: str = "ok") -> RealisedSnapshot:
        return RealisedSnapshot(account_id=id_, fy_start=2026, status=status,
                                fetched_at=fetched.astimezone(UTC).replace(tzinfo=None))

    thu_9am = at(12, 9)
    fresh = thu_9am + timedelta(hours=10)
    accounts = [
        account("never"),
        account("yesterday"),
        account("today"),
        account("failed_recently"),
        account("failed_long_ago"),
        account("upstox_expired", "upstox", expires=thu_9am - timedelta(hours=1)),
        account("upstox_fresh", "upstox", expires=fresh),
    ]
    snaps = {
        "yesterday": snap("yesterday", at(11, 9)),
        "today": snap("today", at(12, 7, 30)),
        "failed_recently": snap("failed_recently", at(12, 8), "error"),
        "failed_long_ago": snap("failed_long_ago", at(12, 7, 0), "error"),
    }

    assert accounts_due(accounts, snaps, thu_9am) == {
        "never", "yesterday", "failed_long_ago", "upstox_fresh"
    }
    assert accounts_due(accounts, snaps, at(12, 6, 59)) == set()  # before 7 AM
    assert accounts_due(accounts, snaps, at(14, 9)) == set()  # Saturday


def test_financial_year() -> None:
    assert FinancialYear.containing(date(2026, 11, 12)).label == "2026-27"
    assert FinancialYear.containing(date(2027, 3, 31)).start == 2026
    assert FinancialYear.containing(date(2027, 4, 1)).start == 2027


async def test_realised_endpoint_combines_accounts(seeded_client) -> None:  # noqa: F811
    state = deps.get_state()
    fy = FinancialYear.containing(date.today())
    payload = {
        "charges": "469.67",
        "trades": [
            {"symbol": "BONFIG", "isin": "INE28SO01013", "category": "short_term",
             "entry_date": "2026-10-22", "exit_date": "2026-10-27", "quantity": "350",
             "buy_value": "205100", "sell_value": "219100", "profit": "14000"},
            {"symbol": "SBIFUNDS", "isin": "INE640G01020", "category": "short_term",
             "entry_date": "2026-07-20", "exit_date": "2026-08-04", "quantity": "344",
             "buy_value": "197456", "sell_value": "199520", "profit": "2064"},
            {"symbol": "SBIFUNDS", "isin": "INE640G01020", "category": "short_term",
             "entry_date": "2026-07-20", "exit_date": "2026-09-23", "quantity": "56",
             "buy_value": "32144", "sell_value": "30710.4", "profit": "-1433.6"},
        ],
    }
    async with state.session_factory() as db:
        kite = (
            await db.execute(Account.__table__.select().where(Account.broker == "kite"))
        ).first()
        db.add(RealisedSnapshot(account_id=kite.id, fy_start=fy.start, status="ok",
                                payload=json.dumps(payload), fetched_at=datetime.now(UTC)))
        await db.commit()

    resp = await seeded_client.get("/api/realised")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["fy"]["start"] == fy.start
    assert body["totals"]["short_term"] == "14630.40"
    assert body["charges"] == "469.67"
    statuses = {a["broker"]: a["status"] for a in body["accounts"]}
    assert statuses == {"kite": "ok", "angel_one": "not_fetched"}
    sbi = next(s for s in body["stocks"] if s["symbol"] == "SBIFUNDS")
    assert (sbi["trades"], sbi["quantity"], sbi["profit"]) == (2, "400", "630.40")
    assert body["stocks"][0]["symbol"] == "BONFIG"  # most recent exit first


async def test_realised_rejects_unknown_year(seeded_client) -> None:  # noqa: F811
    resp = await seeded_client.get("/api/realised", params={"fy": 1999})
    assert resp.status_code == 400
