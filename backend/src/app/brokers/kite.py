"""Zerodha Kite Connect v3 adapter.

Verified against kite.trade/docs/connect/v3:
- Login: GET kite.zerodha.com/connect/login?v=3&api_key= -> request_token
- Exchange: POST /session/token with checksum = SHA256(api_key + request_token + api_secret)
- Auth header: Authorization: token api_key:access_token, X-Kite-Version: 3
- access_token expires at ~06:00 next day; retail apps get no refresh token.
- TokenException (HTTP 403) -> AuthenticationExpiredError; 429 -> RateLimitError.
"""

import hashlib
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx

from app.brokers.base import (
    BrokerHolding,
    BrokerPosition,
    BrokerProfile,
    BrokerSession,
    system_ssl_context,
)
from app.brokers.errors import (
    AuthenticationExpiredError,
    BrokerConnectionError,
    BrokerError,
    RateLimitError,
)
from app.portfolio.models import BrokerName, Exchange, InstrumentType, SecurityIdentity
from app.portfolio.money import to_decimal

BASE_URL = "https://api.kite.trade"
LOGIN_URL = "https://kite.zerodha.com/connect/login"


class KiteAdapter:
    broker = BrokerName.KITE
    base_url = BASE_URL

    def __init__(self, api_key: str, api_secret: str) -> None:
        self._api_key = api_key
        self._api_secret = api_secret

    def create_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url, timeout=30, verify=system_ssl_context()
        )

    def login_url(self, state: str) -> str:
        return f"{LOGIN_URL}?v=3&api_key={self._api_key}&redirect_params=state%3D{state}"

    async def exchange_token(self, callback_params: Mapping[str, str]) -> BrokerSession:
        request_token = callback_params.get("request_token", "")
        if not request_token:
            raise BrokerError("Kite did not return a request token.", broker=self.broker)
        checksum = hashlib.sha256(
            f"{self._api_key}{request_token}{self._api_secret}".encode()
        ).hexdigest()
        async with self.create_client() as client:
            resp = await client.post(
                "/session/token",
                data={
                    "api_key": self._api_key,
                    "request_token": request_token,
                    "checksum": checksum,
                },
                headers={"X-Kite-Version": "3"},
            )
        self._raise_for_status(resp)
        data = resp.json()["data"]
        return BrokerSession(
            access_token=data["access_token"],
            # Retail Kite apps get no refresh token; expires ~06:00 next day.
            expires_at=_next_kite_expiry(),
            broker_user_id=data.get("user_id", ""),
        )

    async def refresh_session(self, session: BrokerSession) -> BrokerSession:
        raise AuthenticationExpiredError(
            "Zerodha sessions expire daily at 6 AM. Reconnect to continue.", broker=self.broker
        )

    async def fetch_profile(self, session: BrokerSession) -> BrokerProfile:
        async with self.create_client() as client:
            resp = await client.get("/user/profile", headers=self._headers(session))
        self._raise_for_status(resp)
        data = resp.json()["data"]
        return BrokerProfile(
            broker_user_id=data.get("user_id", ""), user_name=data.get("user_name", "")
        )

    async def fetch_holdings(
        self, session: BrokerSession, client: httpx.AsyncClient
    ) -> list[BrokerHolding]:
        resp = await client.get("/portfolio/holdings", headers=self._headers(session))
        self._raise_for_status(resp)
        return [self._normalize_holding(row) for row in resp.json().get("data", [])]

    async def fetch_positions(
        self, session: BrokerSession, client: httpx.AsyncClient
    ) -> list[BrokerPosition]:
        resp = await client.get("/portfolio/positions", headers=self._headers(session))
        self._raise_for_status(resp)
        net = resp.json().get("data", {}).get("net", [])
        positions = [self._normalize_position(row) for row in net]
        return [p for p in positions if p.quantity != 0]

    def _headers(self, session: BrokerSession) -> dict[str, str]:
        return {
            "X-Kite-Version": "3",
            "Authorization": f"token {self._api_key}:{session.access_token}",
        }

    def _raise_for_status(self, resp: httpx.Response) -> None:
        if resp.status_code < 400:
            return
        error_type = ""
        try:
            error_type = resp.json().get("error_type", "")
        except ValueError:
            pass
        if resp.status_code == 403 or error_type == "TokenException":
            raise AuthenticationExpiredError(
                "Zerodha connection expired. Reconnect to refresh holdings.", broker=self.broker
            )
        if resp.status_code == 429:
            raise RateLimitError("Zerodha rate limit reached.", broker=self.broker)
        if resp.status_code >= 500:
            raise BrokerConnectionError("Zerodha is temporarily unavailable.", broker=self.broker)
        raise BrokerError(f"Zerodha request failed ({resp.status_code}).", broker=self.broker)

    @staticmethod
    def _normalize_holding(row: dict[str, Any]) -> BrokerHolding:
        return BrokerHolding(
            identity=SecurityIdentity(
                instrument_type=InstrumentType.EQUITY,
                isin=row.get("isin") or None,
                exchange=Exchange(row["exchange"]),
                tradingsymbol=row["tradingsymbol"],
            ),
            quantity=to_decimal(row.get("quantity", 0)) + to_decimal(row.get("t1_quantity", 0)),
            average_cost=to_decimal(row.get("average_price", 0)),
            last_price=_optional_decimal(row.get("last_price")),
            prev_close=_optional_decimal(row.get("close_price")),
            instrument_token=str(row["instrument_token"]) if row.get("instrument_token") else None,
            broker_symbol=row["tradingsymbol"],
        )

    @staticmethod
    def _normalize_position(row: dict[str, Any]) -> BrokerPosition:
        instrument_type = (
            InstrumentType.EQUITY
            if row.get("exchange") in ("NSE", "BSE")
            else InstrumentType.FUTURES
        )
        return BrokerPosition(
            identity=SecurityIdentity(
                instrument_type=instrument_type,
                isin=None,
                exchange=Exchange(row["exchange"]),
                tradingsymbol=row["tradingsymbol"],
            ),
            quantity=to_decimal(row.get("quantity", 0)),
            average_price=to_decimal(row.get("average_price", 0)),
            last_price=_optional_decimal(row.get("last_price")),
            prev_close=_optional_decimal(row.get("close_price")),
            product=row.get("product", ""),
            realized_pnl=to_decimal(row.get("realised", 0)),
        )


def _optional_decimal(value: object) -> Decimal | None:
    if value in (None, ""):
        return None
    return to_decimal(value)  # type: ignore[arg-type]


def _next_kite_expiry() -> datetime:
    now = datetime.now(UTC)
    # Kite tokens die at ~06:00 IST (00:30 UTC) the next day.
    expiry = (now + timedelta(days=1)).replace(hour=0, minute=30, second=0, microsecond=0)
    if now.hour == 0 and now.minute < 30:
        expiry = now.replace(hour=0, minute=30, second=0, microsecond=0)
    return expiry
