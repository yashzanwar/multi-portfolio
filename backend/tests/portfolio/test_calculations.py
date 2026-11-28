"""Tests for app.portfolio.calculations — the financial correctness core."""

from decimal import Decimal

from app.portfolio.calculations import (
    current_value,
    day_pnl,
    invested_value,
    pnl_percent,
    unrealized_pnl,
    weighted_average_cost,
)


class TestWeightedAverageCost:
    def test_spec_example_10_at_100_plus_20_at_150(self) -> None:
        # Spec's canonical case: total cost 4000, WAC 133.33...
        lots = [(Decimal("10"), Decimal("100")), (Decimal("20"), Decimal("150"))]
        wac = weighted_average_cost(lots)
        assert wac == Decimal("4000") / Decimal("30")
        assert round(wac, 2) == Decimal("133.33")

    def test_never_average_of_averages(self) -> None:
        # (100 + 150) / 2 = 125 must NOT be the answer.
        lots = [(Decimal("10"), Decimal("100")), (Decimal("20"), Decimal("150"))]
        assert weighted_average_cost(lots) != Decimal("125")

    def test_single_lot(self) -> None:
        assert weighted_average_cost([(Decimal("5"), Decimal("250.50"))]) == Decimal("250.50")

    def test_zero_total_quantity_returns_zero(self) -> None:
        assert weighted_average_cost([]) == Decimal("0")

    def test_fractional_quantities(self) -> None:
        wac = weighted_average_cost(
            [(Decimal("0.5"), Decimal("100")), (Decimal("1.5"), Decimal("200"))]
        )
        assert wac == Decimal("175")

    def test_extreme_quantity_skew(self) -> None:
        # 1 share at 1000 + 9999 shares at 10 must be dominated by the cheap lot.
        wac = weighted_average_cost(
            [(Decimal("1"), Decimal("1000")), (Decimal("9999"), Decimal("10"))]
        )
        assert wac == (Decimal("1000") + Decimal("99990")) / Decimal("10000")


class TestPnl:
    def test_unrealized_profit(self) -> None:
        assert unrealized_pnl(Decimal("356300"), Decimal("309875")) == Decimal("46425")

    def test_unrealized_loss(self) -> None:
        assert unrealized_pnl(Decimal("9000"), Decimal("10000")) == Decimal("-1000")

    def test_pnl_percent_profit(self) -> None:
        pct = pnl_percent(Decimal("46425"), Decimal("309875"))
        assert pct is not None
        assert round(pct, 2) == Decimal("14.98")

    def test_pnl_percent_zero_basis_is_none(self) -> None:
        assert pnl_percent(Decimal("100"), Decimal("0")) is None

    def test_day_pnl(self) -> None:
        # 250 qty, ltp 1425.20, prev close 1420.00
        assert day_pnl(Decimal("250"), Decimal("1425.20"), Decimal("1420.00")) == Decimal("1300.00")

    def test_day_pnl_negative(self) -> None:
        assert day_pnl(Decimal("10"), Decimal("95"), Decimal("100")) == Decimal("-50")


class TestValues:
    def test_invested_value(self) -> None:
        assert invested_value(Decimal("250"), Decimal("1239.50")) == Decimal("309875.00")

    def test_current_value(self) -> None:
        assert current_value(Decimal("250"), Decimal("1425.20")) == Decimal("356300.00")
