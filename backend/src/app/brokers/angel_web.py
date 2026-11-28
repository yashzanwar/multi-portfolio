"""Angel One realised P&L from its web reports (SmartAPI has no P&L endpoint).

Web login: client code -> OTP (read from Gmail) -> 4-digit PIN. The Profit & Loss
page loads `api-posttrade.angelone.in/v2/pnl`; we capture that request's headers
and replay it, inside the logged-in browser context, for the exact FY dates.
"""

import asyncio
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from app.brokers.browser_login import LoginRun, browser_page
from app.brokers.errors import BrokerError
from app.portfolio.models import BrokerName
from app.portfolio.money import to_decimal
from app.portfolio.realised import FinancialYear, RealisedReport, RealisedTrade
from app.services.gmail_otp import GmailOtpReader

LOGIN_URL = "https://www.angelone.in/login/"
PNL_PAGE = "https://www.angelone.in/trade/reports/profit-loss"
PNL_API = "https://api-posttrade.angelone.in/v2/pnl"
OTP_SENDER = "donotreply@angelone.in"
SEGMENTS = ["EQUITY", "FNO", "COMMODITY", "CURRENCY"]
OTP_INPUT = "[id='login|input|verify_otp']"
PIN_INPUT = "[id='login|input|mpin']"
# Headers the browser sets itself; everything else is replayed as captured.
SKIP_HEADERS = {"content-length", "host", "connection", "accept-encoding", "cookie"}


async def fetch_angel_realised(
    client_code: str, pin: str, gmail: GmailOtpReader, fy: FinancialYear
) -> RealisedReport:
    async with browser_page(BrokerName.ANGEL_ONE, stealth=True) as run:
        await _login(run, client_code, pin, gmail)

        captured: asyncio.Future[tuple[dict[str, str], dict[str, Any]]] = (
            asyncio.get_running_loop().create_future()
        )

        async def on_request(req: Any) -> None:
            if req.url.startswith(PNL_API) and req.method == "POST" and not captured.done():
                captured.set_result((await req.all_headers(), json.loads(req.post_data or "{}")))

        run.page.context.on("request", lambda r: asyncio.ensure_future(on_request(r)))
        run.step("open profit & loss report")
        await run.page.goto(PNL_PAGE)
        try:
            headers, body = await asyncio.wait_for(captured, timeout=60)
        except TimeoutError as exc:
            raise BrokerError(
                "Angel One's P&L page did not load its data.", broker=BrokerName.ANGEL_ONE
            ) from exc

        end = min(fy.last_day, date.today())
        run.step(f"fetch P&L {fy.first_day} to {end}")
        resp = await run.page.context.request.post(
            PNL_API,
            headers={k: v for k, v in headers.items() if k.lower() not in SKIP_HEADERS
                     and not k.startswith(":")},
            data=json.dumps(
                {
                    "party_code": body.get("party_code") or client_code,
                    "start_date": fy.first_day.isoformat(),
                    "end_date": end.isoformat(),
                    "segments": SEGMENTS,
                }
            ),
        )
        if resp.status != 200:
            raise BrokerError(
                f"Angel One P&L request failed ({resp.status}).", broker=BrokerName.ANGEL_ONE
            )
        payload = await resp.json()
    return parse_angel_pnl(payload)


async def _login(run: LoginRun, client_code: str, pin: str, gmail: GmailOtpReader) -> None:
    page = run.page
    run.step("open angel login")
    await page.goto(LOGIN_URL)
    await page.get_by_text("Login with Client ID").click()
    client_input = await run.wait_visible("#client_id", "Angel One login page did not load.")
    await client_input.fill(client_code)
    since = datetime.now(UTC)
    await page.get_by_role("button", name="PROCEED").click()

    otp_input = await run.wait_visible(
        OTP_INPUT, "Angel One did not send an OTP (device blocked or wrong client code)."
    )
    run.step("waiting for OTP email")
    otp = await gmail.wait_for_otp(OTP_SENDER, since, timeout_s=90)
    await otp_input.fill(otp)
    await page.get_by_role("button", name="PROCEED").click()

    pin_input = await run.wait_visible(PIN_INPUT, "Angel One rejected the OTP.")
    run.step("fill PIN")
    await pin_input.fill(pin)
    await page.get_by_role("button", name="PROCEED").click()
    try:
        await page.wait_for_url("**/trade/**", timeout=45_000)
    except Exception as exc:
        raise BrokerError(
            "Angel One rejected the PIN.", broker=BrokerName.ANGEL_ONE,
            detail=await run.error_detail(),
        ) from exc
    run.step("logged in", page.url)


def parse_angel_pnl(payload: dict[str, Any]) -> RealisedReport:
    """Flatten Angel's per-scrip rows into per-lot trades (gross profit) + charges."""
    rows = (payload.get("response") or {}).get("realised_profit") or []
    trades: list[RealisedTrade] = []
    charges = Decimal("0")
    for row in rows:
        segment = str(row.get("segment") or "").upper()
        delivery = str(row.get("trade_type") or "").upper() == "DEL"
        for lot in row.get("profit") or []:
            buy_date, sell_date = _date(lot.get("buy_date")), _date(lot.get("sell_date"))
            if segment == "FNO":
                category = "fno"
            elif segment != "EQUITY":
                category = "other"
            elif not delivery:
                category = "intraday"
            elif buy_date and sell_date and (sell_date - buy_date).days > 365:
                category = "long_term"
            else:
                category = "short_term"
            charges += to_decimal(lot.get("charges") or 0)
            trades.append(
                RealisedTrade(
                    symbol=_contract_name(str(row.get("trading_symbol") or "")),
                    isin=row.get("isin") or None,
                    category=category,
                    entry_date=buy_date,
                    exit_date=sell_date,
                    quantity=to_decimal(lot.get("quantity") or 0),
                    buy_value=to_decimal(lot.get("buy_value") or 0),
                    sell_value=to_decimal(lot.get("sell_value") or 0),
                    profit=to_decimal(lot.get("profit") or 0),
                )
            )
    return RealisedReport(trades=trades, charges=charges)


def _contract_name(raw: str) -> str:
    """'COALINDIA OPTSTK 2026-09-29 PE 400.0000' -> 'COALINDIA 400 PE 29 Sep 26'."""
    parts = raw.split()
    if len(parts) < 3 or not parts[1].startswith(("FUT", "OPT")):
        return raw
    try:
        expiry = datetime.strptime(parts[2], "%Y-%m-%d").strftime("%d %b %y")
    except ValueError:
        return raw
    if parts[1].startswith("FUT"):
        return f"{parts[0]} FUT {expiry}"
    if len(parts) >= 5:
        strike = f"{Decimal(parts[4]).normalize():f}"
        return f"{parts[0]} {strike} {parts[3]} {expiry}"
    return raw


def _date(value: Any) -> date | None:
    if not value:
        return None
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
