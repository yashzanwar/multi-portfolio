"""Unattended Zerodha Kite web login: user ID + password + TOTP."""

from app.brokers.browser_login import LoginRun, fresh_totp, run_browser_login
from app.brokers.errors import BrokerError
from app.portfolio.models import BrokerName

TOTP_INPUT = 'input[type="number"], input[label*="TOTP"], input#totp'


async def kite_browser_login(
    login_url: str, user_id: str, password: str, totp_secret: str
) -> dict[str, str]:
    """Return the callback query params (request_token, status, ...)."""

    async def steps(run: LoginRun) -> None:
        page = run.page
        run.step("fill user id + password", page.url)
        await page.fill("#userid", user_id)
        await page.fill("#password", password)
        await page.click('button[type="submit"]')

        totp_input = await run.wait_visible(
            TOTP_INPUT, "Zerodha rejected the user ID or password."
        )
        code = await fresh_totp(totp_secret)
        run.step("fill TOTP", page.url)
        await totp_input.fill(code)
        # Kite usually auto-submits on the 6th digit; click only if still on the form.
        if await run.click_if_visible('button[type="submit"]'):
            run.step("clicked submit after TOTP")
        # First login for a new API app shows an "Authorize" consent screen.
        await run.await_token('button:has-text("Authorize")')

    params = await run_browser_login(
        BrokerName.KITE, login_url, lambda url: "request_token=" in url, steps
    )
    if params.get("status") not in (None, "success") or not params.get("request_token"):
        raise BrokerError("Zerodha login did not return a request token.", broker=BrokerName.KITE)
    return params
