"""Money arithmetic for the domain core.

All financial values are Decimal. Quantization happens only at the
serialization boundary, never mid-calculation.
"""

from decimal import ROUND_HALF_UP, Decimal

# Two paise precision for INR presentation.
MONEY_QUANT = Decimal("0.01")

# Higher precision for rates/ratios that are not currency.
RATE_QUANT = Decimal("0.0001")


def quantize_money(value: Decimal) -> Decimal:
    """Round a monetary value to paise for presentation only."""
    return value.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


def quantize_rate(value: Decimal) -> Decimal:
    return value.quantize(RATE_QUANT, rounding=ROUND_HALF_UP)


def to_decimal(value: int | float | str | Decimal) -> Decimal:
    """Parse a broker-supplied numeric into Decimal without float contamination."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    return Decimal(value)
