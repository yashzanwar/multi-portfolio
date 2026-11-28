"""Build the arbitrage universe from Angel One's daily scrip master:
every NSE stock that has stock futures (FUTSTK) on NFO, for the nearest
two expiries."""

from collections.abc import Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.algo.models import ArbPair

INSTRUMENT_MASTER_URL = (
    "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
)


def _parse_expiry(raw: str) -> date | None:
    try:
        return datetime.strptime(raw.strip().upper(), "%d%b%Y").date()
    except ValueError:
        return None


def _tick_size(raw: object) -> Decimal:
    # Angel publishes tick_size in paise, e.g. "5.000000" -> Rs 0.05.
    try:
        value = Decimal(str(raw)) / 100
    except (InvalidOperation, ValueError):
        return Decimal("0.05")
    return value if value > 0 else Decimal("0.05")


def build_pairs(
    rows: Iterable[Mapping[str, Any]], today: date, *, expiries_per_stock: int = 2
) -> list[ArbPair]:
    equities: dict[str, tuple[str, str, Decimal]] = {}
    futures: dict[str, list[tuple[date, str, str, int]]] = {}
    for row in rows:
        exch = row.get("exch_seg")
        name = str(row.get("name") or "")
        symbol = str(row.get("symbol") or "")
        token = str(row.get("token") or "")
        if not name or not token:
            continue
        if exch == "NSE" and symbol.endswith("-EQ"):
            equities[name] = (token, symbol, _tick_size(row.get("tick_size")))
        elif exch == "NFO" and row.get("instrumenttype") == "FUTSTK":
            expiry = _parse_expiry(str(row.get("expiry") or ""))
            try:
                lot = int(Decimal(str(row.get("lotsize") or 0)))
            except InvalidOperation:
                continue
            if expiry and expiry >= today and lot > 0:
                futures.setdefault(name, []).append((expiry, token, symbol, lot))

    pairs: list[ArbPair] = []
    for name, contracts in futures.items():
        equity = equities.get(name)
        if equity is None:
            continue
        spot_token, spot_symbol, tick = equity
        for expiry, fut_token, fut_symbol, lot in sorted(contracts)[:expiries_per_stock]:
            pairs.append(
                ArbPair(
                    symbol=name,
                    expiry=expiry,
                    lot_size=lot,
                    spot_token=spot_token,
                    spot_symbol=spot_symbol,
                    fut_token=fut_token,
                    fut_symbol=fut_symbol,
                    tick_size=tick,
                )
            )
    return sorted(pairs, key=lambda p: (p.symbol, p.expiry))
