"""Zerodha realised P&L from Console's Tax P&L report (no Kite Connect API for it).

Logs in to console.zerodha.com through the Kite login (user ID + password + TOTP),
generates the Tax P&L for a financial year, reads the summary JSON the page loads
and downloads the tradewise Excel for the per-stock list.
"""

import asyncio
import io
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.brokers.browser_login import LoginRun, browser_page, fresh_totp
from app.brokers.errors import BrokerError
from app.portfolio.models import BrokerName
from app.portfolio.money import to_decimal
from app.portfolio.realised import FinancialYear, RealisedReport, RealisedTrade

TAXPNL_URL = "https://console.zerodha.com/reports/taxpnl"
TOTP_INPUT = 'input[type="number"], input[label*="TOTP"], input#totp'
REPORT_TIMEOUT_S = 120

SECTION_CATEGORY = {
    "equity - intraday": "intraday",
    "equity - short term": "short_term",
    "equity - long term": "long_term",
    "equity - buyback": "other",
    "mutual funds": "other",
    "f&o": "fno",
    "currency": "other",
    "commodity": "other",
}


async def fetch_zerodha_realised(
    user_id: str, password: str, totp_secret: str, fy: FinancialYear
) -> RealisedReport:
    async with browser_page(BrokerName.KITE, accept_downloads=True) as run:
        page = run.page
        summary: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()

        async def on_response(resp: Any) -> None:
            if "/api/reports/taxpnl" not in resp.url or summary.done():
                return
            try:
                body = await resp.json()
            except Exception:
                return
            data = (body or {}).get("data") or {}
            if data.get("state") == "SUCCESS" and not summary.done():
                summary.set_result(data.get("result") or {})

        page.on("response", lambda r: asyncio.ensure_future(on_response(r)))

        run.step("open console tax P&L")
        await page.goto(TAXPNL_URL)
        await _login(run, user_id, password, totp_secret)

        fy_select = await run.wait_visible("select", "Console Tax P&L page did not load.")
        run.step(f"select FY {fy.start}-{fy.start + 1}", page.url)
        await fy_select.select_option(label=f"{fy.start}-{fy.start + 1}")
        await page.locator('button[type="submit"]').first.click()
        try:
            result = await asyncio.wait_for(summary, timeout=REPORT_TIMEOUT_S)
        except TimeoutError as exc:
            raise BrokerError(
                "Zerodha Console did not finish the Tax P&L report.",
                broker=BrokerName.KITE,
                detail=await run.error_detail(),
            ) from exc

        run.step("download tradewise report")
        async with page.expect_download(timeout=REPORT_TIMEOUT_S * 1000) as download_info:
            await page.get_by_text("Download", exact=True).first.click()
        download = await download_info.value
        path = await download.path()
        if path is None:
            raise BrokerError("Zerodha Console download failed.", broker=BrokerName.KITE)
        xlsx = await asyncio.to_thread(Path(path).read_bytes)

    report = parse_taxpnl_xlsx(xlsx)
    report.charges = sum(
        (to_decimal(seg.get("charges") or 0) for seg in result.values() if isinstance(seg, dict)),
        Decimal("0"),
    )
    return report


async def _login(run: LoginRun, user_id: str, password: str, totp_secret: str) -> None:
    page = run.page
    user_input = await run.wait_visible("#userid", "Zerodha login page did not load.")
    run.step("fill user id + password", page.url)
    await user_input.fill(user_id)
    await page.fill("#password", password)
    await page.click('button[type="submit"]')
    totp_input = await run.wait_visible(TOTP_INPUT, "Zerodha rejected the user ID or password.")
    run.step("fill TOTP", page.url)
    await totp_input.fill(await fresh_totp(totp_secret))
    try:
        await page.wait_for_url("https://console.zerodha.com/**", timeout=30_000)
    except Exception:
        await run.click_if_visible('button[type="submit"]')
        await page.wait_for_url("https://console.zerodha.com/**", timeout=30_000)


def parse_taxpnl_xlsx(content: bytes) -> RealisedReport:
    """Parse the 'Tradewise Exits' sheet of Console's Tax P&L Excel."""
    import openpyxl  # type: ignore[import-untyped]

    workbook = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    sheet = next(
        (ws for ws in workbook.worksheets if ws.title.lower().startswith("tradewise exits")),
        None,
    )
    if sheet is None:
        raise BrokerError("Tax P&L Excel has no 'Tradewise Exits' sheet.", broker=BrokerName.KITE)

    trades: list[RealisedTrade] = []
    category: str | None = None
    columns: dict[str, int] = {}
    for raw in sheet.iter_rows(values_only=True):
        cells = [c for c in raw if c not in (None, "")]
        if not cells:
            continue
        first = str(cells[0]).strip()
        if len(cells) == 1 and first.lower() in SECTION_CATEGORY:
            category, columns = SECTION_CATEGORY[first.lower()], {}
            continue
        if first == "Symbol":
            columns = {str(name).strip(): i for i, name in enumerate(raw) if name}
            continue
        if category is None or not columns or "Profit" not in columns:
            continue
        row = _Row(raw, columns)
        if row.get("Profit") in (None, ""):
            continue
        trades.append(
            RealisedTrade(
                symbol=str(row.get("Symbol")).rstrip("#"),
                isin=str(row.get("ISIN")) if row.get("ISIN") else None,
                category=category,
                entry_date=_as_date(row.get("Entry Date")),
                exit_date=_as_date(row.get("Exit Date")),
                quantity=to_decimal(row.get("Quantity") or 0),
                buy_value=to_decimal(row.get("Buy Value") or 0),
                sell_value=to_decimal(row.get("Sell Value") or 0),
                profit=to_decimal(row.get("Profit")),
            )
        )
    return RealisedReport(trades=trades)


class _Row:
    def __init__(self, values: tuple[Any, ...], columns: dict[str, int]) -> None:
        self._values, self._columns = values, columns

    def get(self, name: str) -> Any:
        index = self._columns.get(name)
        return self._values[index] if index is not None and index < len(self._values) else None


def _as_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
