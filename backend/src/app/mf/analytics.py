"""Mutual fund analytics: display names, XIRR and FIFO realised gains.

Cash-flow conventions follow the CAS: purchase amounts are positive (net of stamp
duty, which is a separate STAMP_DUTY_TAX line), redemptions are negative with
negative units. So for the investor, cash flow = -amount for unit-bearing rows.
"""

import re
from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.db.models import MfTransaction

UNITS_TOLERANCE = Decimal("0.01")
DEBT_NO_LTCG_FROM = date(2023, 4, 1)  # Finance Act 2023: specified MF gains are always short term
DEBT_24M_FROM = date(2024, 7, 23)


# ---------------------------------------------------------------- names

_SPLIT = re.compile(r"\s-\s?|\s+(?=(?:direct|regular|growth)\b)", re.IGNORECASE)


def display_name(scheme: str) -> tuple[str, str]:
    """Split a CAS scheme name into the fund name and its plan.

    'Axis Large Cap Fund - Direct Growth (Non Demat)' -> ('Axis Large Cap Fund', 'Direct · Growth')
    """
    text = " ".join(scheme.split("(")[0].split())
    match = _SPLIT.search(text)
    name, rest = (text[: match.start()], text[match.start():]) if match else (text, "")
    name = name.strip(" -")
    if name.isupper():
        name = name.title()
    else:
        name = re.sub(r"\bFUND\b", "Fund", name)
    lower = rest.lower()
    plan = [
        label
        for label, words in (
            ("Direct", ("direct",)),
            ("Regular", ("regular",)),
            ("Growth", ("growth",)),
            ("IDCW", ("idcw", "dividend")),
        )
        if any(w in lower for w in words)
    ]
    return name or text, " · ".join(plan)


# ---------------------------------------------------------------- XIRR

def xirr(flows: list[tuple[date, Decimal]]) -> Decimal | None:
    """Annualised return (%) for dated cash flows (negative = invested)."""
    points = [(d, float(v)) for d, v in flows if v]
    if not any(v > 0 for _, v in points) or not any(v < 0 for _, v in points):
        return None
    start = min(d for d, _ in points)
    years = [((d - start).days / 365.0, v) for d, v in points]

    def npv(rate: float) -> float:
        return float(sum(v / (1 + rate) ** t for t, v in years))

    low, high = -0.9999, 10.0
    f_low, f_high = npv(low), npv(high)
    if f_low * f_high > 0:
        return None
    for _ in range(200):
        mid = (low + high) / 2
        f_mid = npv(mid)
        if abs(f_mid) < 1e-7:
            break
        if f_low * f_mid < 0:
            high = mid
        else:
            low, f_low = mid, f_mid
    return Decimal(str(round(mid * 100, 4)))


def cash_flows(txns: Iterable[MfTransaction]) -> list[tuple[date, Decimal]]:
    out: list[tuple[date, Decimal]] = []
    for t in txns:
        if t.amount is None:
            continue
        if t.units:
            out.append((t.txn_date, -t.amount))
        elif t.txn_type == "STAMP_DUTY_TAX":
            out.append((t.txn_date, -t.amount))
        elif t.txn_type == "DIVIDEND_PAYOUT":
            out.append((t.txn_date, abs(t.amount)))
    return out


def history_complete(txns: Iterable[MfTransaction], held_units: Decimal) -> bool:
    """True when the transactions explain every unit held (no opening balance)."""
    total = sum((t.units for t in txns if t.units), Decimal("0"))
    return abs(total - held_units) <= UNITS_TOLERANCE


# ---------------------------------------------------------------- realised (FIFO)

def _plus_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # 29 Feb
        return day.replace(year=day.year + years, day=28)


@dataclass
class _OpenLot:
    buy_date: date
    units: Decimal
    cost_per_unit: Decimal


@dataclass(frozen=True)
class RealisedLot:
    folio: str
    isin: str
    scheme: str
    category: str  # short_term | long_term
    buy_date: date
    sell_date: date
    units: Decimal
    cost: Decimal
    proceeds: Decimal

    @property
    def profit(self) -> Decimal:
        return self.proceeds - self.cost


def gain_category(fund_type: str, bought: date, sold: date) -> str:
    if fund_type.upper() == "EQUITY":
        return "long_term" if sold > _plus_years(bought, 1) else "short_term"
    if bought >= DEBT_NO_LTCG_FROM:
        return "short_term"
    years = 2 if sold >= DEBT_24M_FROM else 3
    return "long_term" if sold > _plus_years(bought, years) else "short_term"


def realised_lots(
    txns: list[MfTransaction], fund_types: dict[str, str]
) -> tuple[list[RealisedLot], set[tuple[str, str]]]:
    """FIFO-match sells to buys per folio+scheme. Returns lots and the (folio, isin)
    pairs whose history was too short to match every sold unit."""
    by_fund: dict[tuple[str, str], list[MfTransaction]] = defaultdict(list)
    for t in txns:
        by_fund[(t.folio, t.isin)].append(t)
    lots_out: list[RealisedLot] = []
    incomplete: set[tuple[str, str]] = set()
    for (folio, isin), rows in by_fund.items():
        rows.sort(key=lambda t: (t.txn_date, 0 if (t.units or 0) > 0 else 1))
        stamp: dict[date, Decimal] = defaultdict(Decimal)
        for t in rows:
            if t.txn_type == "STAMP_DUTY_TAX" and t.amount:
                stamp[t.txn_date] += t.amount
        fund_type = fund_types.get(isin, "")
        open_lots: deque[_OpenLot] = deque()
        for t in rows:
            if not t.units:
                continue
            if t.units > 0:
                cost = (t.amount or Decimal("0")) + stamp.pop(t.txn_date, Decimal("0"))
                open_lots.append(_OpenLot(t.txn_date, t.units, cost / t.units))
                continue
            to_sell = -t.units
            proceeds_total = abs(t.amount or Decimal("0"))
            while to_sell > 0 and open_lots:
                lot = open_lots[0]
                used = min(lot.units, to_sell)
                lots_out.append(
                    RealisedLot(
                        folio=folio,
                        isin=isin,
                        scheme=t.scheme,
                        category=gain_category(fund_type, lot.buy_date, t.txn_date),
                        buy_date=lot.buy_date,
                        sell_date=t.txn_date,
                        units=used,
                        cost=used * lot.cost_per_unit,
                        proceeds=proceeds_total * used / -t.units,
                    )
                )
                to_sell -= used
                lot.units -= used
                if lot.units <= 0:
                    open_lots.popleft()
            if to_sell > UNITS_TOLERANCE:
                incomplete.add((folio, isin))
    return lots_out, incomplete
