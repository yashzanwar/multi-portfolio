from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.db.models import MfHolding, MfTransaction
from app.mf.analytics import display_name, gain_category, realised_lots, xirr
from app.mf.cas_import import apply_nav, statement_from_dict, store_statement
from app.mf.nav import parse_nav_file
from app.mf.portfolio import build_portfolio


def _cas(units: str = "100.500", txns: list[dict] | None = None, extra: bool = True) -> dict:
    schemes = [
        {
            "scheme": "Axis  Large Cap Fund - Direct Growth",
            "isin": "INF846K01DP8",
            "amfi": "120465",
            "type": "EQUITY",
            "rta": "KFINTECH",
            "close": units,
            "valuation": {"date": "2026-11-19", "nav": "74.52", "cost": "5000.00"},
            "transactions": txns
            or [
                {"date": "2026-11-18", "description": "SIP", "amount": "1000.00",
                 "units": "13.4", "nav": "74.40", "type": "PURCHASE_SIP"},
            ],
        }
    ]
    if extra:
        schemes.append(
            {
                "scheme": "Old Fund",
                "isin": "INF000000001",
                "amfi": None,
                "type": "DEBT",
                "close": "0.000",
                "valuation": {"date": "2026-11-19", "nav": "10", "cost": "0"},
                "transactions": [],
            }
        )
    return {
        "statement_period": {"from_": "01-Apr-2026", "to": "20-Nov-2026"},
        "folios": [{"folio": "9104 / 0", "amc": "Axis Mutual Fund", "schemes": schemes}],
    }


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        yield s
    await engine.dispose()


def test_statement_from_dict_normalises_fields() -> None:
    st = statement_from_dict(_cas())
    assert st.period_to == date(2026, 11, 20)
    s = st.schemes[0]
    assert s.scheme == "Axis Large Cap Fund - Direct Growth"
    assert s.units == Decimal("100.500")
    assert s.nav_date == date(2026, 11, 19)
    assert s.transactions[0].amount == Decimal("1000.00")


async def test_store_skips_zero_balance_and_dedupes_transactions(session) -> None:
    await store_statement(session, statement_from_dict(_cas()))
    await store_statement(session, statement_from_dict(_cas()))
    holdings = (await session.execute(select(MfHolding))).scalars().all()
    assert [h.isin for h in holdings] == ["INF846K01DP8"]
    assert len((await session.execute(select(MfTransaction))).scalars().all()) == 1


async def test_store_removes_fully_redeemed_holdings(session) -> None:
    await store_statement(session, statement_from_dict(_cas()))
    await store_statement(session, statement_from_dict(_cas(units="0")))
    assert (await session.execute(select(MfHolding))).scalars().all() == []


def test_apply_nav_tracks_previous_and_ignores_older() -> None:
    row = MfHolding(nav=Decimal("10"), nav_date=date(2026, 11, 18))
    apply_nav(row, Decimal("11"), date(2026, 11, 19))
    assert (row.prev_nav, row.nav) == (Decimal("10"), Decimal("11"))
    apply_nav(row, Decimal("9"), date(2026, 11, 17))
    assert row.nav == Decimal("11")
    apply_nav(row, Decimal("11.5"), date(2026, 11, 19))  # same-day correction
    assert (row.prev_nav, row.nav) == (Decimal("10"), Decimal("11.5"))


def test_parse_nav_file_maps_code_and_isins() -> None:
    text = (
        "Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;"
        "Net Asset Value;Date\n\nOpen Ended Schemes(Equity Scheme - Large Cap Fund)\n\n"
        "Axis Mutual Fund\n"
        "120465;INF846K01DP8;-;Axis Large Cap Fund - Direct Growth;75.10;20-Nov-2026\n"
        "999;INF0;INF1;Bad;N.A.;20-Nov-2026\n"
    )
    navs = parse_nav_file(text)
    assert navs["120465"] == (Decimal("75.10"), date(2026, 11, 20))
    assert navs["INF846K01DP8"] == navs["120465"]
    assert "-" not in navs and "999" not in navs


def test_build_schemes_aggregates_folios() -> None:
    def row(folio: str, units: str, cost: str) -> MfHolding:
        return MfHolding(
            folio=folio, isin="X", scheme="Fund", amc="A", category="EQUITY",
            units=Decimal(units), cost=Decimal(cost), nav=Decimal("20"),
            prev_nav=Decimal("19"), nav_date=date(2026, 11, 20),
        )

    [s] = build_portfolio([row("1", "10", "100"), row("2", "5", "50")], []).schemes
    assert s.units == Decimal("15")
    assert s.current_value == Decimal("300.00")
    assert s.pnl == Decimal("150.00")
    assert s.day_change == Decimal("15.00")
    assert len(s.folios) == 2


@pytest.mark.parametrize(
    ("raw", "name", "plan"),
    [
        ("Axis Large Cap Fund - Direct Growth (Non Demat)", "Axis Large Cap Fund",
         "Direct · Growth"),
        ("Aditya Birla Sun Life Large Cap Fund -Growth-Direct Plan",
         "Aditya Birla Sun Life Large Cap Fund", "Direct · Growth"),
        ("Kotak Flexi Cap Fund Direct Growth", "Kotak Flexi Cap Fund", "Direct · Growth"),
        ("NIPPON INDIA SMALL CAP FUND - DIRECT GROWTH PLAN GROWTH OPTION (Non Demat)",
         "Nippon India Small Cap Fund", "Direct · Growth"),
        ("Franklin India Mid Cap FUND - Direct Plan - Growth", "Franklin India Mid Cap Fund",
         "Direct · Growth"),
        ("Axis ELSS- Tax Saver Fund - Direct Growth (Non Demat)", "Axis ELSS- Tax Saver Fund",
         "Direct · Growth"),
        ("HDFC Balanced Advantage Fund - Regular Plan - Growth (Non",
         "HDFC Balanced Advantage Fund", "Regular · Growth"),
    ],
)
def test_display_name(raw: str, name: str, plan: str) -> None:
    assert display_name(raw) == (name, plan)


def test_xirr_matches_simple_annual_return() -> None:
    r = xirr([(date(2025, 1, 1), Decimal("-1000")), (date(2026, 1, 1), Decimal("1100"))])
    assert r is not None and abs(r - Decimal("10")) < Decimal("0.01")
    assert xirr([(date(2025, 1, 1), Decimal("-1000"))]) is None


def _txn(day: str, units: str, amount: str, kind: str = "PURCHASE") -> MfTransaction:
    return MfTransaction(
        folio="F", isin="I", scheme="Fund", txn_date=date.fromisoformat(day), txn_type=kind,
        units=Decimal(units), amount=Decimal(amount),
    )


def test_realised_lots_fifo_and_categories() -> None:
    txns = [
        _txn("2024-01-01", "10", "1000"),
        _txn("2025-06-01", "10", "1500"),
        _txn("2025-07-01", "-15", "-2400", "REDEMPTION"),
    ]
    lots, incomplete = realised_lots(txns, {"I": "EQUITY"})
    assert not incomplete
    assert [(lot.category, lot.units, lot.cost, lot.proceeds) for lot in lots] == [
        ("long_term", Decimal("10"), Decimal("1000"), Decimal("1600")),
        ("short_term", Decimal("5"), Decimal("750"), Decimal("800")),
    ]


def test_realised_lots_flags_missing_history() -> None:
    _, incomplete = realised_lots([_txn("2025-07-01", "-5", "-500", "REDEMPTION")], {})
    assert incomplete == {("F", "I")}


def test_debt_gains_after_april_2023_are_short_term() -> None:
    assert gain_category("DEBT", date(2023, 5, 1), date(2026, 6, 1)) == "short_term"
    assert gain_category("DEBT", date(2020, 5, 1), date(2025, 6, 1)) == "long_term"


async def test_same_day_identical_sips_are_both_kept(session) -> None:
    sip = {"date": "2026-11-18", "description": "SIP", "amount": "1000.00",
           "units": "13.4", "nav": "74.40", "type": "PURCHASE_SIP"}
    data = _cas(txns=[sip, dict(sip)])
    await store_statement(session, statement_from_dict(data))
    await store_statement(session, statement_from_dict(data))
    assert len((await session.execute(select(MfTransaction))).scalars().all()) == 2
