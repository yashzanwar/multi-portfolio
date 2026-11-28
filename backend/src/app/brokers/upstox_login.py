"""Unattended Upstox web login: mobile number + TOTP + 6-digit PIN.

Requires TOTP to be enabled as the Upstox 2FA method (Upstox app > Profile >
Security > Two-factor authentication), otherwise Upstox sends an SMS OTP that
cannot be automated.
"""

from collections.abc import Callable

from app.brokers.browser_login import LoginRun, fresh_totp, run_browser_login
from app.brokers.errors import BrokerError
from app.portfolio.models import BrokerName

MOBILE_INPUT = "#mobileNum"
GET_OTP = "#getOtp"
OTP_INPUT = '#otpNum, input[autocomplete="one-time-code"], input[maxlength="6"]'
OTP_CONTINUE = '#continueBtn, button[type="submit"]'
PIN_INPUT = '#pinCode, input[type="password"]'
PIN_CONTINUE = '#pinContinueBtn, button[type="submit"]'


async def upstox_browser_login(
    login_url: str,
    redirect_uri: str,
    mobile: str,
    pin: str,
    totp_secret: str,
) -> dict[str, str]:
    """Return the callback query params (code, state)."""

    async def steps(run: LoginRun) -> None:
        page = run.page
        mobile_input = await run.wait_visible(MOBILE_INPUT, "Upstox login page did not load.")
        run.step("fill mobile number", page.url)
        await mobile_input.fill(mobile)
        await page.click(GET_OTP)

        otp_input = await run.wait_visible(OTP_INPUT, "Upstox did not ask for the 2FA code.")
        heading = (await page.locator("body").inner_text())[:160].replace("\n", " | ")
        run.step(f"2FA screen: {heading}", page.url)
        await otp_input.fill(await fresh_totp(totp_secret))
        if await run.click_if_visible(OTP_CONTINUE):
            run.step("submitted TOTP")

        pin_input = await run.wait_visible(
            PIN_INPUT, "Upstox rejected the TOTP (is TOTP enabled as 2FA?)."
        )
        run.step("fill PIN", page.url)
        await pin_input.fill(pin)
        if await run.click_if_visible(PIN_CONTINUE):
            run.step("submitted PIN")

        await run.await_token('button:has-text("Allow"), button:has-text("Authorize")')

    params = await run_browser_login(
        BrokerName.UPSTOX, login_url, _is_callback(redirect_uri), steps
    )
    if not params.get("code"):
        raise BrokerError("Upstox login did not return an authorization code.",
                          broker=BrokerName.UPSTOX)
    return params


def _is_callback(redirect_uri: str) -> Callable[[str], bool]:
    base = redirect_uri.split("?", 1)[0].rstrip("/")
    return lambda url: url.split("?", 1)[0].rstrip("/") == base and "code=" in url
