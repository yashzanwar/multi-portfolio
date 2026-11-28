"""Request a detailed CAMS + KFintech CAS by email through the camsonline.com form.

The form is guarded by invisible reCAPTCHA, which rejects headless browsers. It
runs in real Chrome (a visible window for ~30s) with a persistent profile, the
automation flags hidden and human-paced input, which passes the score check.
"""

import asyncio
import random
import re
from datetime import date
from typing import Any

from app.brokers.browser_login import DEBUG_DIR, _dump_debug
from app.brokers.errors import BrokerConfigurationError, BrokerError
from app.logging import get_logger

log = get_logger(__name__)

CAS_URL = "https://www.camsonline.com/Investors/Statements/Consolidated-Account-Statement"
PROFILE_DIR = DEBUG_DIR.parent / "cams-chrome-profile"
SOURCE = "cams"
REFERENCE = re.compile(r"reference number is\s*([A-Z0-9]+)", re.IGNORECASE)
ERROR_TOAST = re.compile(r"unable to process|try again|invalid|not registered", re.IGNORECASE)
TOASTS = "snack-bar-container, .mat-snack-bar-container, [class*=toast], .swal2-popup"

Page = Any


async def request_cas(email: str, pdf_password: str, from_date: date | None = None) -> str:
    """Submit the CAS form; returns the CAMS reference number on success.

    `from_date` None = current financial year; otherwise that date until today."""
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:  # pragma: no cover - depends on optional extra
        raise BrokerConfigurationError(
            "CAS requests need Playwright. Run: pip install -e '.[autologin]'", broker=SOURCE
        ) from exc

    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        try:
            context = await pw.chromium.launch_persistent_context(
                str(PROFILE_DIR),
                channel="chrome",
                headless=False,
                args=["--disable-blink-features=AutomationControlled", "--window-size=1280,900"],
                ignore_default_args=["--enable-automation"],
                viewport={"width": 1280, "height": 900},
                locale="en-IN",
                timezone_id="Asia/Kolkata",
            )
        except Exception as exc:
            raise BrokerConfigurationError(
                "Could not start Google Chrome for the CAS request. Is Chrome installed?",
                broker=SOURCE,
                detail=str(exc)[:200],
            ) from exc
        page = context.pages[0] if context.pages else await context.new_page()
        try:
            await page.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
            )
            return await _submit(page, email, pdf_password, from_date)
        except BrokerError:
            await _dump_debug("cams", page)
            raise
        except Exception as exc:
            await _dump_debug("cams", page)
            raise BrokerError(
                "The CAMS form changed or did not respond.", broker=SOURCE, detail=str(exc)[:300]
            ) from exc
        finally:
            await context.close()


async def _submit(page: Page, email: str, pdf_password: str, from_date: date | None) -> str:
    log.info("cas_request.open")
    await page.goto(CAS_URL, wait_until="networkidle", timeout=60_000)
    for _ in range(5):
        await page.mouse.move(random.randint(200, 1000), random.randint(200, 700), steps=15)  # noqa: S311
        await page.wait_for_timeout(400)
    await _dismiss_popups(page)

    await page.locator("#mat-radio-3 .mat-radio-container, #mat-radio-3 label").first.click()
    await page.wait_for_timeout(1000)
    if not await page.locator("input[type=radio][value=detailed]").is_checked():
        raise BrokerError("Could not select the Detailed statement type.", broker=SOURCE)
    if from_date is not None:
        await _choose(page, "SP")
        await _set_date(page, "input[formcontrolname=from_date]", from_date)
    # Include folios redeemed during the period so their sells (realised gains) arrive.
    await _choose(page, "YT")

    await _type(page, "input[formcontrolname=email_id]", email)
    await _type(page, "#password", pdf_password)
    await _type(page, "#confirmPassword", pdf_password)
    await page.wait_for_timeout(1200)
    await page.mouse.move(480, 500, steps=20)
    log.info("cas_request.submit")
    await page.locator("button[type=submit]:has-text('Submit')").click()

    for _ in range(60):  # up to ~18s
        await page.wait_for_timeout(300)
        body = str(await page.locator("body").inner_text())
        match = REFERENCE.search(body)
        if match:
            log.info("cas_request.accepted", reference=match.group(1))
            return match.group(1)
        for text in await page.locator(TOASTS).all_inner_texts():
            if ERROR_TOAST.search(text):
                raise BrokerError(
                    "CAMS rejected the CAS request.", broker=SOURCE, detail=text.strip()[:200]
                )
    raise BrokerError("CAMS did not confirm the CAS request.", broker=SOURCE)


async def _choose(page: Page, value: str) -> None:
    radio = page.locator(f"input[type=radio][value={value}]")
    await page.locator("mat-radio-button", has=radio).locator("label").first.click()
    await page.wait_for_timeout(600)
    if not await radio.is_checked():
        raise BrokerError(f"Could not select the '{value}' option on the CAS form.", broker=SOURCE)


async def _set_date(page: Page, selector: str, day: date) -> None:
    """Pick `day` through the Material datepicker UI (the input itself is read-only)."""
    text = day.strftime("%d-%b-%Y")
    field = page.locator(selector)
    form_field = page.locator("mat-form-field", has=field)
    toggle = form_field.locator("mat-datepicker-toggle button")
    await (toggle.first if await toggle.count() else field).click()
    calendar = page.locator("mat-calendar")
    await calendar.wait_for(state="visible", timeout=10_000)
    await calendar.locator(".mat-calendar-period-button").click()  # -> multi-year view
    await page.wait_for_timeout(400)
    year_cell = calendar.locator(
        ".mat-calendar-body-cell", has_text=re.compile(rf"^\s*{day.year}\s*$")
    )
    for _ in range(10):
        if await year_cell.count():
            break
        await calendar.locator(".mat-calendar-previous-button").click()
        await page.wait_for_timeout(300)
    await year_cell.first.click()
    await page.wait_for_timeout(400)
    month = day.strftime("%b").upper()
    await calendar.locator(
        ".mat-calendar-body-cell", has_text=re.compile(rf"^\s*{month}\s*$", re.IGNORECASE)
    ).first.click()
    await page.wait_for_timeout(400)
    await calendar.locator(
        ".mat-calendar-body-cell", has_text=re.compile(rf"^\s*{day.day}\s*$")
    ).first.click()
    await page.wait_for_timeout(600)
    if await field.input_value() != text:
        raise BrokerError(
            "Could not set the CAS start date.", broker=SOURCE,
            detail=f"got {await field.input_value()!r}",
        )


async def _dismiss_popups(page: Page) -> None:
    await page.wait_for_timeout(1500)
    for selector in (
        "button:has-text('ACCEPT')",
        ".cdk-overlay-container button:has-text('close')",
        ".cdk-overlay-container .close",
        ".cdk-overlay-container mat-icon",
    ):
        locator = page.locator(selector).first
        try:
            if await locator.count() and await locator.is_visible():
                await locator.click(timeout=1500)
                await page.wait_for_timeout(600)
        except Exception:  # noqa: S110 - popups vary; best effort
            pass
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(600)
    backdrop = page.locator(".cdk-overlay-backdrop")
    if await backdrop.count():
        await backdrop.first.click(position={"x": 5, "y": 5}, force=True)
        await page.wait_for_timeout(600)


async def _type(page: Page, selector: str, text: str) -> None:
    await page.click(selector)
    await asyncio.sleep(random.uniform(0.2, 0.5))  # noqa: S311
    for ch in text:
        await page.keyboard.type(ch)
        await asyncio.sleep(random.uniform(0.06, 0.18))  # noqa: S311
