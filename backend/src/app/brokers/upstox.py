"""Upstox API v2 adapter.

Verified against upstox.com/developer/api-documentation:
- OAuth2 auth-code: GET /v2/login/authorization/dialog
  (response_type=code, client_id, redirect_uri, state)
- Exchange: POST /v2/login/authorization/token (form-encoded, grant_type=authorization_code)
- Tokens expire daily (~03:30 IST). No refresh token on the standard flow.
- Holdings: GET /v2/portfolio/long-term-holdings (Bearer auth)
- instrument_token format: "NSE_EQ|INE528G01035"
"""

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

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
from app.portfolio.realised import FinancialYear, RealisedReport, RealisedTrade

BASE_URL = "https://api.upstox.com"


class UpstoxAdapter:
    broker = BrokerName.UPSTOX
    base_url = BASE_URL

    def __init__(self, client_id: str, client_secret: str, redirect_uri: str) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._redirect_uri = redirect_uri

    def create_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url, timeout=30, verify=system_ssl_context()
        )

    def login_url(self, state: str) -> str:
        params = urlencode(
            {
                "response_type": "code",
                "client_id": self._client_id,
                "redirect_uri": self._redirect_uri,
                "state": state,
            }
        )
        return f"{BASE_URL}/v2/login/authorization/dialog?{params}"

    async def exchange_token(self, callback_params: Mapping[str, str]) -> BrokerSession:
        code = callback_params.get("code", "")
        if not code:
            raise BrokerError("Upstox did not return an authorization code.", broker=self.broker)
        async with self.create_client() as client:
            resp = await client.post(
            "/v2/login/authorization/token",
                data={
                    "code": code,
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "redirect_uri": self._redirect_uri,
                    "grant_type": "authorization_code",
                },
                headers={
                    "accept": "application/json",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
        self._raise_for_status(resp)
        data = resp.json()
        return BrokerSession(
            access_token=data["access_token"],
            expires_at=_next_upstox_expiry(),
            broker_user_id=data.get("user_id", ""),
        )

    async def refresh_session(self, session: BrokerSession) -> BrokerSession:
        raise AuthenticationExpiredError(
            "Upstox sessions expire daily at 3:30 AM. Reconnect to continue.", broker=self.broker
        )

    @property
    def client_id(self) -> str:
        return self._client_id

    @property
    def redirect_uri(self) -> str:
        return self._redirect_uri

    async def request_access_token(self) -> datetime | None:
        """Official approval flow: Upstox notifies the user (app/WhatsApp); on approval
        the token is POSTed to the app's Notifier Webhook URL."""
        async with self.create_client() as client:
            resp = await client.post(
                f"/v3/login/auth/token/request/{self._client_id}",
                json={"client_secret": self._client_secret},
                headers={"accept": "application/json"},
            )
        self._raise_for_status(resp)
        expiry = (resp.json().get("data") or {}).get("authorization_expiry")
        return datetime.fromtimestamp(int(expiry) / 1000, UTC) if expiry else None

    async def fetch_realised(self, session: BrokerSession, fy: FinancialYear) -> RealisedReport:
        """Realised P&L for a financial year via the official Trade P&L API."""
        fy_code = f"{str(fy.start)[-2:]}{str(fy.start + 1)[-2:]}"
        trades: list[RealisedTrade] = []
        charges = Decimal("0")
        async with self.create_client() as client:
            headers = self._headers(session)
            for segment in ("EQ", "FO", "CD", "COM"):
                params: dict[str, Any] = {"segment": segment, "financial_year": fy_code}
                meta = await client.get(
                    "/v2/trade/profit-loss/metadata", params=params, headers=headers
                )
                self._raise_for_status(meta)
                info = meta.json().get("data") or {}
                count = int(info.get("trades_count") or 0)
                if count:
                    size = int(info.get("page_size_limit") or 500)
                    for page in range(1, (count + size - 1) // size + 1):
                        resp = await client.get(
                            "/v2/trade/profit-loss/data",
                            params={**params, "page_number": page, "page_size": size},
                            headers=headers,
                        )
                        self._raise_for_status(resp)
                        trades += [
                            _realised_trade(segment, row) for row in resp.json().get("data") or []
                        ]
                cost = await client.get(
                    "/v2/trade/profit-loss/charges", params=params, headers=headers
                )
                self._raise_for_status(cost)
                breakdown = (cost.json().get("data") or {}).get("charges_breakdown") or {}
                charges += to_decimal(breakdown.get("total") or 0)
        return RealisedReport(trades=trades, charges=charges)

    @staticmethod
    def session_from_webhook(payload: Mapping[str, Any]) -> BrokerSession:
        if payload.get("message_type") != "access_token" or not payload.get("access_token"):
            raise BrokerError("Unexpected Upstox webhook payload.", broker=BrokerName.UPSTOX)
        expires_at = payload.get("expires_at")
        return BrokerSession(
            access_token=str(payload["access_token"]),
            expires_at=datetime.fromtimestamp(int(expires_at) / 1000, UTC)
            if expires_at
            else _next_upstox_expiry(),
            broker_user_id=str(payload.get("user_id") or ""),
        )

    async def fetch_profile(self, session: BrokerSession) -> BrokerProfile:
        async with self.create_client() as client:
            resp = await client.get("/v2/user/profile", headers=self._headers(session))
        self._raise_for_status(resp)
        data = resp.json().get("data") or {}
        return BrokerProfile(
            broker_user_id=data.get("user_id", ""), user_name=data.get("user_name", "")
        )

    async def fetch_holdings(
        self, session: BrokerSession, client: httpx.AsyncClient
    ) -> list[BrokerHolding]:
        resp = await client.get("/v2/portfolio/long-term-holdings", headers=self._headers(session))
        self._raise_for_status(resp)
        rows = resp.json().get("data") or []
        return [self._normalize_holding(row) for row in rows]

    async def fetch_positions(
        self, session: BrokerSession, client: httpx.AsyncClient
    ) -> list[BrokerPosition]:
        resp = await client.get(
            "/v2/portfolio/short-term-positions", headers=self._headers(session)
        )
        self._raise_for_status(resp)
        rows = resp.json().get("data") or []
        positions = [self._normalize_position(row) for row in rows]
        return [p for p in positions if p.quantity != 0]

    def _headers(self, session: BrokerSession) -> dict[str, str]:
        return {
            "accept": "application/json",
            "Authorization": f"Bearer {session.access_token}",
        }

    def _raise_for_status(self, resp: httpx.Response) -> None:
        if resp.status_code < 400:
            return
        if resp.status_code in (401, 403):
            raise AuthenticationExpiredError(
                "Upstox connection expired. Reconnect to refresh holdings.", broker=self.broker
            )
        if resp.status_code == 429:
            raise RateLimitError("Upstox rate limit reached.", broker=self.broker)
        if resp.status_code >= 500:
            raise BrokerConnectionError("Upstox is temporarily unavailable.", broker=self.broker)
        raise BrokerError(f"Upstox request failed ({resp.status_code}).", broker=self.broker)

    @staticmethod
    def _normalize_holding(row: dict[str, Any]) -> BrokerHolding:
        return BrokerHolding(
            identity=SecurityIdentity(
                instrument_type=InstrumentType.EQUITY,
                isin=row.get("isin") or None,
                exchange=Exchange(row.get("exchange", "NSE")),
                tradingsymbol=row.get("trading_symbol") or row.get("tradingsymbol", ""),
            ),
            quantity=to_decimal(row.get("quantity", 0)) + to_decimal(row.get("t1_quantity", 0)),
            average_cost=to_decimal(row.get("average_price", 0)),
            last_price=_optional_decimal(row.get("last_price")),
            prev_close=_optional_decimal(row.get("close_price")),
            instrument_token=row.get("instrument_token") or None,
            broker_symbol=row.get("tradingsymbol", ""),
        )

    @staticmethod
    def _normalize_position(row: dict[str, Any]) -> BrokerPosition:
        return BrokerPosition(
            identity=SecurityIdentity(
                instrument_type=InstrumentType.EQUITY
                if row.get("exchange") in ("NSE", "BSE")
                else InstrumentType.FUTURES,
                isin=None,
                exchange=Exchange(row.get("exchange", "NSE")),
                tradingsymbol=row.get("trading_symbol") or row.get("tradingsymbol", ""),
            ),
            quantity=to_decimal(row.get("quantity", 0)),
            average_price=to_decimal(row.get("average_price") or row.get("buy_price") or 0),
            last_price=_optional_decimal(row.get("last_price")),
            prev_close=_optional_decimal(row.get("close_price")),
            product=row.get("product", ""),
            realized_pnl=to_decimal(row.get("realised_pnl") or 0),
        )


def _optional_decimal(value: object) -> Decimal | None:
    if value in (None, ""):
        return None
    return to_decimal(value)  # type: ignore[arg-type]


def _realised_trade(segment: str, row: Mapping[str, Any]) -> RealisedTrade:
    buy_date = _ddmmyyyy(row.get("buy_date"))
    sell_date = _ddmmyyyy(row.get("sell_date"))
    if segment != "EQ":
        category = "fno" if segment == "FO" else "other"
    elif buy_date and sell_date and buy_date == sell_date:
        category = "intraday"
    elif buy_date and sell_date and (sell_date - buy_date).days > 365:
        category = "long_term"  # listed equity held more than 12 months
    else:
        category = "short_term"
    buy = to_decimal(row.get("buy_amount") or 0)
    sell = to_decimal(row.get("sell_amount") or 0)
    return RealisedTrade(
        symbol=str(row.get("scrip_name") or ""),
        isin=row.get("isin") or None,
        category=category,
        entry_date=buy_date,
        exit_date=sell_date,
        quantity=to_decimal(row.get("quantity") or 0),
        buy_value=buy,
        sell_value=sell,
        profit=sell - buy,
    )


def _ddmmyyyy(value: object) -> date | None:
    if not value:
        return None
    return datetime.strptime(str(value), "%d-%m-%Y").date()


def _next_upstox_expiry() -> datetime:
    # Upstox tokens expire ~03:30 IST (22:00 UTC previous day).
    now = datetime.now(UTC)
    expiry = now.replace(hour=22, minute=0, second=0, microsecond=0)
    if now >= expiry:
        expiry += timedelta(days=1)
    return expiry
