"""Shared headless-browser login machinery for brokers without a direct login API.

Each broker module supplies the page steps; this module launches Chromium,
captures the OAuth redirect (including 302s, which Playwright's route handlers
miss), logs every step, and saves a screenshot + HTML when something fails.

Requires the optional "autologin" extras: `pip install -e '.[autologin]'` and
`playwright install chromium`. Set BROKER_LOGIN_HEADFUL=1 to watch the browser.
"""

import asyncio
import os
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pyotp

from app.brokers.errors import BrokerConfigurationError, BrokerError
from app.logging import get_logger

log = get_logger(__name__)
DEBUG_DIR = Path(__file__).resolve().parents[3] / "data" / "debug"
LOGIN_TIMEOUT_MS = 45_000
ERROR_TEXT = ".su-message.error, p.error, .error, [role=alert], [class*='error' i]"

Page = Any
Steps = Callable[["LoginRun"], Awaitable[None]]


def _headful() -> bool:
    return "1" in (os.environ.get("BROKER_LOGIN_HEADFUL"), os.environ.get("KITE_LOGIN_HEADFUL"))


def redact(url: str) -> str:
    return re.sub(r"(request_token|code|sess_id)=[^&]+", r"\1=***", url)


class LoginRun:
    """Handle passed to broker-specific steps."""

    def __init__(self, broker: str, page: Page, captured: "asyncio.Future[str]") -> None:
        self.broker = broker
        self.page = page
        self.captured = captured

    def step(self, name: str, url: str = "") -> None:
        log.info("browser_login.step", broker=self.broker, step=name,
                 url=redact(url) if url else None)

    async def error_detail(self) -> str:
        error = self.page.locator(ERROR_TEXT)
        try:
            for i in range(min(await error.count(), 5)):
                text = str(await error.nth(i).inner_text()).strip()
                if text:
                    return text[:200]
        except Exception:  # noqa: S110 - best effort only
            pass
        return ""

    async def wait_visible(
        self, selector: str, message: str, timeout_ms: int | None = None
    ) -> Any:
        locator = self.page.locator(selector).first
        try:
            await locator.wait_for(state="visible", timeout=timeout_ms or LOGIN_TIMEOUT_MS)
        except Exception as exc:
            detail = await self.error_detail()
            raise BrokerError(message, broker=self.broker, detail=detail) from exc
        return locator

    async def click_if_visible(self, selector: str) -> bool:
        locator = self.page.locator(selector)
        if self.captured.done() or not await locator.count():
            return False
        if not await locator.first.is_visible():
            return False
        try:
            await locator.first.click(timeout=3_000)
        except Exception:  # noqa: S110 - page may already be navigating away
            pass
        return True

    async def await_token(self, consent_selector: str | None = None) -> None:
        try:
            await asyncio.wait_for(asyncio.shield(self.captured), timeout=8)
            return
        except TimeoutError:
            self.step("no token yet", self.page.url)
        if consent_selector and await self.click_if_visible(consent_selector):
            self.step("clicked consent")
        try:
            await asyncio.wait_for(self.captured, timeout=LOGIN_TIMEOUT_MS / 1000)
        except TimeoutError as exc:
            raise BrokerError(
                "Login timed out before the broker redirected back.",
                broker=self.broker,
                detail=await self.error_detail(),
            ) from exc


async def fresh_totp(secret: str) -> str:
    totp = pyotp.TOTP(secret)
    # Avoid submitting a code that expires mid-request.
    if totp.interval - (int(time.time()) % totp.interval) < 3:
        await asyncio.sleep(3)
    return totp.now()


async def run_browser_login(
    broker: str,
    login_url: str,
    is_callback: Callable[[str], bool],
    steps: Steps,
) -> dict[str, str]:
    """Run `steps`, then return the query params of the captured callback URL."""
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:  # pragma: no cover - depends on optional extra
        raise BrokerConfigurationError(
            "Auto-login needs Playwright. Run: pip install -e '.[autologin]' "
            "&& playwright install chromium",
            broker=broker,
        ) from exc

    captured: asyncio.Future[str] = asyncio.get_running_loop().create_future()

    def seen(url: str) -> None:
        if url and is_callback(url) and not captured.done():
            captured.set_result(url)

    async with async_playwright() as pw:
        headful = _headful()
        browser = await pw.chromium.launch(headless=not headful, slow_mo=250 if headful else 0)
        try:
            context = await browser.new_context()

            async def capture(route, request) -> None:  # type: ignore[no-untyped-def]
                seen(request.url)
                await route.abort()

            # Route handlers don't fire for 302-redirected requests (how brokers hand
            # back the token), so also watch every request and redirect Location.
            await context.route(is_callback, capture)
            context.on("request", lambda req: seen(req.url))
            context.on(
                "response",
                lambda resp: seen(resp.headers.get("location", ""))
                if resp.status in (301, 302, 303, 307, 308)
                else None,
            )
            page = await context.new_page()
            page.set_default_timeout(LOGIN_TIMEOUT_MS)
            run = LoginRun(broker, page, captured)

            def on_navigated(frame: Any) -> None:
                if frame == page.main_frame:
                    run.step("navigated", frame.url)

            page.on("framenavigated", on_navigated)
            try:
                run.step("open login page")
                await page.goto(login_url)
                try:
                    await steps(run)
                except BaseException:
                    # The broker often redirects mid-step (e.g. Kite auto-submits on the
                    # 6th TOTP digit); Playwright then cancels the in-flight page call,
                    # sometimes before the redirect event reaches us. Give the capture a
                    # moment: if the token arrives, that's success. A genuine task
                    # cancellation (app shutdown) still propagates.
                    task = asyncio.current_task()
                    if task is not None and task.cancelling():
                        raise
                    try:
                        await asyncio.wait_for(asyncio.shield(captured), timeout=5)
                    except TimeoutError:
                        pass
                    if not captured.done():
                        raise
                    run.step("redirect interrupted page steps (ok)")
                url = captured.result()
                run.step("captured redirect", url)
            except BaseException:
                await _dump_debug(broker, page)
                raise
        finally:
            await browser.close()

    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


STEALTH_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@asynccontextmanager
async def browser_page(
    broker: str, *, accept_downloads: bool = False, stealth: bool = False
) -> AsyncIterator[LoginRun]:
    """A fresh browser page for scraping flows (not OAuth). Logs steps and dumps a
    screenshot + HTML if the body raises. `stealth` makes headless Chromium look
    like regular desktop Chrome (Angel One rejects obvious automation)."""
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:  # pragma: no cover - depends on optional extra
        raise BrokerConfigurationError(
            "This needs Playwright. Run: pip install -e '.[autologin]' "
            "&& playwright install chromium",
            broker=broker,
        ) from exc
    never: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    async with async_playwright() as pw:
        headful = _headful()
        browser = await pw.chromium.launch(
            headless=not headful,
            slow_mo=250 if headful else 0,
            args=["--disable-blink-features=AutomationControlled"] if stealth else [],
        )
        try:
            options: dict[str, Any] = {"accept_downloads": accept_downloads}
            if stealth:
                options.update(
                    user_agent=STEALTH_UA,
                    locale="en-IN",
                    timezone_id="Asia/Kolkata",
                    viewport={"width": 1366, "height": 850},
                )
            context = await browser.new_context(**options)
            if stealth:
                await context.add_init_script(
                    "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
                )
            page = await context.new_page()
            page.set_default_timeout(LOGIN_TIMEOUT_MS)
            run = LoginRun(broker, page, never)
            try:
                yield run
            except BaseException:
                await _dump_debug(broker, page)
                raise
        finally:
            never.cancel()
            await browser.close()


async def _dump_debug(broker: str, page: Page) -> None:
    """Save a screenshot + HTML of the page where login got stuck."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    shot = DEBUG_DIR / f"{broker}-login-{stamp}.png"
    html = DEBUG_DIR / f"{broker}-login-{stamp}.html"
    try:
        await page.screenshot(path=str(shot), full_page=True)
        html.write_text(await page.content())
        log.warning(
            "browser_login.failed",
            broker=broker,
            url=redact(page.url),
            screenshot=str(shot),
            html=str(html),
        )
    except BaseException as exc:
        log.warning("browser_login.debug_dump_failed", detail=repr(exc)[:200])
