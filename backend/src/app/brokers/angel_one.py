"""Angel One SmartAPI adapter.

Verified against smartapi.angelone.in/docs:
- Auth: POST /rest/auth/angelbroking/user/v1/loginByPassword {clientcode, password, totp}
  -> {jwtToken, refreshToken, feedToken}. Session valid until midnight.
- Renew: POST /rest/auth/angelbroking/jwt/v1/generateTokens {refreshToken}
- Every request needs X-UserType/X-SourceID/X-PrivateKey + Bearer jwt.
- Holdings: GET /rest/secure/angelbroking/portfolio/v1/getAllHolding
  Symbols carry an "-EQ" suffix that must be stripped for canonical identity.
- Positions: GET /rest/secure/angelbroking/order/v1/getPosition
"""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import httpx
import pyotp

from app.brokers.base import (
    BrokerHolding,
    BrokerPosition,
    BrokerProfile,
    BrokerSession,
    system_ssl_context,
)
from app.brokers.errors import (
    AuthenticationExpiredError,
    BrokerConfigurationError,
    BrokerConnectionError,
    BrokerError,
    RateLimitError,
)
from app.portfolio.models import BrokerName, Exchange, InstrumentType, SecurityIdentity
from app.portfolio.money import to_decimal

BASE_URL = "https://apiconnect.angelone.in"


def normalize_totp_secret(value: str) -> str:
    try:
        if value.strip().lower().startswith("otpauth://"):
            otp = pyotp.parse_uri(value.strip())
            if not isinstance(otp, pyotp.TOTP):
                raise ValueError
            secret = otp.secret
        else:
            secret = "".join(value.split()).replace("-", "").upper()
        pyotp.TOTP(secret).byte_secret()
    except (TypeError, ValueError) as exc:
        raise BrokerConfigurationError(
            "Enter the reusable Angel One TOTP setup key, not the 6-digit code.",
            broker=BrokerName.ANGEL_ONE,
        ) from exc
    return secret


def normalize_totp_code(value: str) -> str:
    code = value.strip()
    if len(code) != 6 or not code.isdigit():
        raise BrokerConfigurationError(
            "Enter the current 6-digit Angel One TOTP.", broker=BrokerName.ANGEL_ONE
        )
    return code


class AngelOneBrokerAdapter:
    broker = BrokerName.ANGEL_ONE
    base_url = BASE_URL

    def __init__(
        self,
        api_key: str,
        client_code: str,
        pin: str,
        totp_secret: str | None = None,
        totp_code: str | None = None,
        proxy_url: str | None = None,
    ) -> None:
        self._api_key = api_key
        self._client_code = client_code
        self._pin = pin
        self._totp = pyotp.TOTP(normalize_totp_secret(totp_secret)) if totp_secret else None
        self._totp_code = normalize_totp_code(totp_code) if totp_code else None
        self._proxy_url = proxy_url

    @property
    def api_key(self) -> str:
        return self._api_key

    @property
    def client_code(self) -> str:
        return self._client_code

    @property
    def proxy_url(self) -> str | None:
        return self._proxy_url

    def with_totp_code(self, totp_code: str) -> "AngelOneBrokerAdapter":
        return AngelOneBrokerAdapter(
            api_key=self._api_key,
            client_code=self._client_code,
            pin=self._pin,
            totp_code=totp_code,
            proxy_url=self._proxy_url,
        )

    def create_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=30,
            proxy=self._proxy_url,
            verify=system_ssl_context(),
        )

    def login_url(self, state: str) -> str:
        # Angel auth is automated via TOTP; no interactive redirect is used.
        return ""

    @property
    def can_auto_login(self) -> bool:
        return self._totp is not None

    async def exchange_token(self, callback_params: Mapping[str, str]) -> BrokerSession:
        return await self.login()

    async def login(self) -> BrokerSession:
        """Login with a generated TOTP or a user-supplied one-time code."""
        if self._totp_code:
            totp = self._totp_code
            self._totp_code = None
        elif self._totp:
            totp = self._totp.now()
        else:
            raise BrokerConfigurationError(
                "Enter a fresh 6-digit Angel One TOTP to reconnect.", broker=self.broker
            )
        async with self.create_client() as client:
            resp = await client.post(
                "/rest/auth/angelbroking/user/v1/loginByPassword",
                json={
                    "clientcode": self._client_code,
                    "password": self._pin,
                    "totp": totp,
                },
                headers=self._base_headers(),
            )
        self._raise_for_status(resp)
        body = resp.json()
        if not body.get("status"):
            raise AuthenticationExpiredError(
                f"Angel One login failed: {body.get('message', 'unknown')}", broker=self.broker
            )
        data = body["data"]
        return BrokerSession(
            access_token=data["jwtToken"],
            refresh_token=data.get("refreshToken"),
            feed_token=data.get("feedToken"),
            expires_at=_end_of_day_ist(),
            broker_user_id=self._client_code,
        )

    async def refresh_session(self, session: BrokerSession) -> BrokerSession:
        if not session.refresh_token:
            return await self.login()
        async with self.create_client() as client:
            resp = await client.post(
                "/rest/auth/angelbroking/jwt/v1/generateTokens",
                json={"refreshToken": session.refresh_token},
                headers={
                    **self._base_headers(),
                    "Authorization": f"Bearer {session.access_token}",
                },
            )
        self._raise_for_status(resp)
        body = resp.json()
        if not body.get("status"):
            return await self.login()
        data = body["data"]
        return BrokerSession(
            access_token=data["jwtToken"],
            refresh_token=data.get("refreshToken"),
            feed_token=data.get("feedToken"),
            expires_at=_end_of_day_ist(),
            broker_user_id=self._client_code,
        )

    async def fetch_profile(self, session: BrokerSession) -> BrokerProfile:
        async with self.create_client() as client:
            resp = await client.get(
                "/rest/secure/angelbroking/user/v1/getProfile",
                headers=self._auth_headers(session),
            )
        self._raise_for_status(resp)
        data = resp.json().get("data") or {}
        return BrokerProfile(
            broker_user_id=data.get("clientcode", self._client_code),
            user_name=data.get("name", ""),
        )

    async def fetch_holdings(
        self, session: BrokerSession, client: httpx.AsyncClient
    ) -> list[BrokerHolding]:
        resp = await client.get(
            "/rest/secure/angelbroking/portfolio/v1/getAllHolding",
            headers=self._auth_headers(session),
        )
        self._raise_for_status(resp)
        body = resp.json()
        if not body.get("status"):
            raise BrokerError(
                f"Angel One holdings failed: {body.get('message', 'unknown')}", broker=self.broker
            )
        rows = (body.get("data") or {}).get("holdings") or []
        return [self._normalize_holding(row) for row in rows]

    async def fetch_positions(
        self, session: BrokerSession, client: httpx.AsyncClient
    ) -> list[BrokerPosition]:
        resp = await client.get(
            "/rest/secure/angelbroking/order/v1/getPosition",
            headers=self._auth_headers(session),
        )
        self._raise_for_status(resp)
        rows = resp.json().get("data") or []
        positions = [self._normalize_position(row) for row in rows]
        return [p for p in positions if p.quantity != 0]

    def _base_headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-UserType": "USER",
            "X-SourceID": "WEB",
            "X-ClientLocalIP": "127.0.0.1",
            "X-ClientPublicIP": "127.0.0.1",
            "X-MACAddress": "00:00:00:00:00:00",
            "X-PrivateKey": self._api_key,
        }

    def _auth_headers(self, session: BrokerSession) -> dict[str, str]:
        return {**self._base_headers(), "Authorization": f"Bearer {session.access_token}"}

    def _raise_for_status(self, resp: httpx.Response) -> None:
        if resp.status_code < 400:
            return
        if resp.status_code in (401, 403):
            raise AuthenticationExpiredError("Angel One session expired.", broker=self.broker)
        if resp.status_code == 429:
            raise RateLimitError("Angel One rate limit reached.", broker=self.broker)
        if resp.status_code >= 500:
            raise BrokerConnectionError("Angel One is temporarily unavailable.", broker=self.broker)
        raise BrokerError(f"Angel One request failed ({resp.status_code}).", broker=self.broker)

    @staticmethod
    def _normalize_holding(row: dict[str, Any]) -> BrokerHolding:
        symbol = str(row.get("tradingsymbol", ""))
        canonical = symbol.removesuffix("-EQ")
        return BrokerHolding(
            identity=SecurityIdentity(
                instrument_type=InstrumentType.EQUITY,
                isin=row.get("isin") or None,
                exchange=Exchange(row.get("exchange") or "NSE"),
                tradingsymbol=canonical,
            ),
            # Angel's "quantity" already includes t1quantity (realised + T1).
            quantity=to_decimal(row.get("quantity", 0)),
            average_cost=to_decimal(row.get("averageprice", 0)),
            last_price=_optional_decimal(row.get("ltp")),
            prev_close=_optional_decimal(row.get("close")),
            instrument_token=str(row["symboltoken"]) if row.get("symboltoken") else None,
            broker_symbol=symbol,
        )

    @staticmethod
    def _normalize_position(row: dict[str, Any]) -> BrokerPosition:
        net_qty = row.get("netqty")
        if net_qty is None:
            net_qty = to_decimal(row.get("buyqty", 0)) - to_decimal(row.get("sellqty", 0))
        quantity = to_decimal(net_qty)
        raw_instrument_type = str(row.get("instrumenttype", "")).upper()
        if raw_instrument_type.startswith("OPT"):
            instrument_type = InstrumentType.OPTIONS
        elif raw_instrument_type in ("", "EQ"):
            instrument_type = InstrumentType.EQUITY
        else:
            instrument_type = InstrumentType.FUTURES
        raw_option_type = str(row.get("optiontype") or "").upper()
        return BrokerPosition(
            identity=SecurityIdentity(
                instrument_type=instrument_type,
                isin=None,
                exchange=Exchange(row.get("exchange") or "NSE"),
                tradingsymbol=str(row.get("tradingsymbol", "")).removesuffix("-EQ"),
                option_type=raw_option_type
                if instrument_type is InstrumentType.OPTIONS and raw_option_type in ("CE", "PE")
                else None,
            ),
            quantity=quantity,
            average_price=_position_average_price(row, quantity),
            last_price=_optional_decimal(row.get("ltp")),
            prev_close=_optional_decimal(row.get("close")),
            product=str(row.get("producttype", "")),
            realized_pnl=to_decimal(row.get("realised") or 0),
        )


def _position_average_price(row: dict[str, Any], net_quantity: Decimal) -> Decimal:
    average = to_decimal(row.get("avgnetprice") or 0)
    if average != 0:
        return average

    if net_quantity > 0:
        quantity_fields = ("cfbuyqty", "buyqty")
        amount_fields = ("cfbuyamount", "buyamount")
        side_average = row.get("buyavgprice")
    else:
        quantity_fields = ("cfsellqty", "sellqty")
        amount_fields = ("cfsellamount", "sellamount")
        side_average = row.get("sellavgprice")

    entry_quantity = sum(
        (to_decimal(row.get(field) or 0) for field in quantity_fields), Decimal("0")
    )
    entry_amount = sum(
        (to_decimal(row.get(field) or 0) for field in amount_fields), Decimal("0")
    )
    if entry_quantity != 0 and entry_amount != 0:
        precision = max(0, int(row.get("precision") or 2))
        quantum = Decimal("1").scaleb(-precision)
        return (entry_amount / entry_quantity).quantize(quantum, rounding=ROUND_HALF_UP)

    return to_decimal(row.get("netprice") or side_average or 0)


def _optional_decimal(value: object) -> Decimal | None:
    if value in (None, ""):
        return None
    return to_decimal(value)  # type: ignore[arg-type]


def _end_of_day_ist() -> datetime:
    # Angel sessions expire at midnight IST (18:30 UTC).
    now = datetime.now(UTC)
    expiry = now.replace(hour=18, minute=30, second=0, microsecond=0)
    if now >= expiry:
        expiry += timedelta(days=1)
    return expiry
