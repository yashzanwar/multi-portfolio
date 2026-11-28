"""Tests for app.portfolio.consolidator — multi-broker aggregation correctness."""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import NAMESPACE_DNS, UUID, uuid5

from hypothesis import given
from hypothesis import strategies as st

from app.portfolio.consolidator import AccountMeta, consolidate, summarize
from app.portfolio.models import (
    BrokerName,
    Exchange,
    InstrumentType,
    NormalizedHolding,
    SecurityIdentity,
)

RELIANCE = SecurityIdentity(
    instrument_type=InstrumentType.EQUITY,
    isin="INE002A01018",
    exchange=Exchange.NSE,
    tradingsymbol="RELIANCE",
)
RELIANCE_BSE = RELIANCE.model_copy(update={"exchange": Exchange.BSE})
TCS = SecurityIdentity(
    instrument_type=InstrumentType.EQUITY,
    isin="INE467B01029",
    exchange=Exchange.NSE,
    tradingsymbol="TCS",
)


def account(name: str) -> UUID:
    return uuid5(NAMESPACE_DNS, name)


def holding(
    identity: SecurityIdentity,
    acct: UUID,
    qty: str,
    avg: str,
    ltp: str | None = "1425.20",
    close: str | None = "1420.00",
    as_of: datetime | None = None,
) -> NormalizedHolding:
    return NormalizedHolding(
        account_id=acct,
        identity=identity,
        quantity=Decimal(qty),
        average_cost=Decimal(avg),
        last_price=Decimal(ltp) if ltp is not None else None,
        prev_close=Decimal(close) if close is not None else None,
        **({"as_of": as_of} if as_of is not None else {}),
    )


META = {
    account("kite-personal"): AccountMeta(name="Personal", broker=BrokerName.KITE),
    account("kite-family"): AccountMeta(name="Family", broker=BrokerName.KITE),
    account("angel"): AccountMeta(name="Trading", broker=BrokerName.ANGEL_ONE),
}


class TestConsolidation:
    def test_spec_example_five_accounts_one_security(self) -> None:
        accts = [account(f"a{i}") for i in range(5)]
        lots = [
            holding(RELIANCE, accts[0], "50", "1200"),
            holding(RELIANCE, accts[1], "75", "1250"),
            holding(RELIANCE, accts[2], "25", "1300"),
            holding(RELIANCE, accts[3], "40", "1240"),
            holding(RELIANCE, accts[4], "60", "1260"),
        ]
        result = consolidate(lots, account_meta=META)
        assert len(result) == 1
        row = result[0]
        assert row.quantity == Decimal("250")
        expected_cost = sum(
            Decimal(q) * Decimal(a)
            for q, a in [
                ("50", "1200"),
                ("75", "1250"),
                ("25", "1300"),
                ("40", "1240"),
                ("60", "1260"),
            ]
        )
        assert row.invested_value == expected_cost
        assert row.average_cost == expected_cost / Decimal("250")
        assert row.current_value == Decimal("250") * Decimal("1425.20")
        assert len(row.accounts) == 5

    def test_same_isin_nse_and_bse_is_one_security(self) -> None:
        a1, a2 = account("nse-acct"), account("bse-acct")
        result = consolidate(
            [holding(RELIANCE, a1, "10", "1000"), holding(RELIANCE_BSE, a2, "5", "1000")],
            account_meta=META,
        )
        assert len(result) == 1
        assert result[0].quantity == Decimal("15")

    def test_missing_ltp_marks_stale_and_falls_back_to_cost(self) -> None:
        a1 = account("stale")
        result = consolidate(
            [holding(RELIANCE, a1, "10", "1000", ltp=None, close=None)], account_meta=META
        )
        row = result[0]
        assert row.stale is True
        assert row.ltp is None
        assert row.current_value == row.invested_value
        assert row.unrealized_pnl == Decimal("0")
        assert row.day_pnl is None

    def test_stale_security_does_not_poison_summary(self) -> None:
        a1, a2 = account("ok"), account("stale")
        result = consolidate(
            [
                holding(RELIANCE, a1, "10", "1000"),
                holding(TCS, a2, "5", "2000", ltp=None, close=None),
            ],
            account_meta=META,
        )
        summary = summarize(result)
        assert summary.current_value is not None
        assert summary.stale_accounts == 1
        # TCS valued at cost; RELIANCE at LTP.
        expected = Decimal("10") * Decimal("1425.20") + Decimal("5") * Decimal("2000")
        assert summary.current_value == expected

    def test_zero_quantity_excluded_from_wac_division(self) -> None:
        a1 = account("sold")
        result = consolidate([holding(RELIANCE, a1, "0", "1000")], account_meta=META)
        assert result[0].average_cost == Decimal("0")

    def test_day_pnl_aggregates(self) -> None:
        a1, a2 = account("x"), account("y")
        result = consolidate(
            [holding(RELIANCE, a1, "10", "1000"), holding(RELIANCE, a2, "10", "1100")],
            account_meta=META,
        )
        summary = summarize(result)
        # 20 * (1425.20 - 1420.00)
        assert summary.day_pnl == Decimal("104.00")

    def test_day_pnl_uses_freshest_matching_quote(self) -> None:
        stale = holding(
            RELIANCE,
            account("kite-stale"),
            "10",
            "1000",
            ltp="1341.65",
            close="1335.00",
            as_of=datetime(2026, 9, 10, tzinfo=UTC),
        )
        fresh = holding(
            RELIANCE,
            account("angel-current"),
            "5",
            "1100",
            ltp="1245.40",
            close="1240.00",
            as_of=datetime(2026, 9, 16, tzinfo=UTC),
        )

        row = consolidate([stale, fresh], account_meta=META)[0]

        assert row.ltp == Decimal("1245.40")
        assert row.prev_close == Decimal("1240.00")
        assert row.day_pnl == Decimal("81.00")

    def test_account_slice_breakdown_preserved(self) -> None:
        a1, a2 = account("kite-personal"), account("angel")
        result = consolidate(
            [holding(RELIANCE, a1, "50", "1200"), holding(RELIANCE, a2, "40", "1240")],
            account_meta=META,
        )
        slices = {s.account_name: s for s in result[0].accounts}
        assert slices["Personal"].quantity == Decimal("50")
        assert slices["Trading"].quantity == Decimal("40")


class TestInvariants:
    @given(
        st.lists(
            st.tuples(
                st.decimals(min_value="1", max_value="10000", places=0),
                st.decimals(min_value="1", max_value="5000", places=2),
            ),
            min_size=1,
            max_size=8,
        )
    )
    def test_property_cost_equals_sum_of_lots(self, lots: list[tuple[Decimal, Decimal]]) -> None:
        """Consolidated cost always equals the sum of per-account costs."""
        accts = [account(f"prop-{i}") for i in range(len(lots))]
        rows = [
            holding(RELIANCE, acct, str(qty), str(avg))
            for acct, (qty, avg) in zip(accts, lots, strict=True)
        ]
        result = consolidate(rows, account_meta=META)
        assert len(result) == 1
        row = result[0]
        # Cost basis is exact: consolidated cost equals the sum of lot costs.
        assert row.invested_value == sum(qty * avg for qty, avg in lots)
        # WAC is derived from the exact total, never from rounded division.
        assert row.average_cost == row.invested_value / row.quantity
