"""Groww Trade API adapter.

Verified against groww.in/trade-api/docs/curl:
- Auth (TOTP flow): POST /v1/token/api/access, Bearer <API key>,
  {"key_type": "totp", "totp": "<6 digits>"} -> {"token", "expiry", ...}.
  Tokens expire daily at 06:00 IST; the token endpoint allows 150 calls/day.
- Every other request: Bearer <access token>, Accept: application/json, X-API-VERSION: 1.0.
- Responses: {"status": "SUCCESS", "payload": {...}} or
  {"status": "FAILURE", "error": {"code", "message"}}.
- Holdings: GET /v1/holdings/user -> payload.holdings (no exchange, no LTP).
- Positions: GET /v1/positions/user?segment=CASH|FNO -> payload.positions.
- Profile: GET /v1/user/detail -> payload.ucc.
- LTP: GET /v1/live-data/ltp?segment=..&exchange_symbols=NSE_X,NSE_Y (max 50)
  -> payload {"NSE_X": 123.4}. Best effort: the API plan may not include live data.
"""

import re
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pyotp

from app.brokers.angel_one import normalize_totp_secret as _normalize_totp_secret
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

BASE_URL = "https://api.groww.in"
_FNO_EXCHANGE = {"NSE": Exchange.NFO, "BSE": Exchange.BFO}
_OPTION_SUFFIX = re.compile(r"(CE|PE)$")
_LTP_BATCH = 50


def normalize_totp_secret(value: str) -> str:
    try:
        return _normalize_totp_secret(value)
    except BrokerConfigurationError as exc:
        raise BrokerConfigurationError(
            "Enter the Groww TOTP secret (from 'Generate TOTP token'), not the 6-digit code.",
            broker=BrokerName.GROWW,
        ) from exc


class GrowwAdapter:
    broker = BrokerName.GROWW
    base_url = BASE_URL

    def __init__(self, api_key: str, totp_secret: str) -> None:
        self._api_key = api_key.strip()
        self._totp = pyotp.TOTP(normalize_totp_secret(totp_secret))

    @property
    def api_key(self) -> str:
        return self._api_key

    @property
    def can_auto_login(self) -> bool:
        return True

    def create_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base_url, timeout=30, verify=system_ssl_context())

    def login_url(self, state: str) -> str:
        return ""

    async def exchange_token(self, callback_params: Mapping[str, str]) -> BrokerSession:
        return await self.login()

    async def login(self) -> BrokerSession:
        async with self.create_client() as client:
            resp = await client.post(
                "/v1/token/api/access",
                json={"key_type": "totp", "totp": self._totp.now()},
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            )
        if resp.status_code in (401, 403):
            raise AuthenticationExpiredError(
                f"Groww rejected the API key or TOTP: {_error_message(resp)}", broker=self.broker
            )
        self._raise_for_status(resp)
        body = resp.json()
        token = body.get("token") or (body.get("payload") or {}).get("token")
        if not token:
            raise AuthenticationExpiredError(
                f"Groww login failed: {_error_message(resp)}", broker=self.broker
            )
        session = BrokerSession(access_token=token, expires_at=_next_groww_expiry())
        try:
            profile = await self.fetch_profile(session)
        except BrokerError:
            return session
        return session.model_copy(update={"broker_user_id": profile.broker_user_id})

    async def refresh_session(self, session: BrokerSession) -> BrokerSession:
        return await self.login()

    async def fetch_profile(self, session: BrokerSession) -> BrokerProfile:
        async with self.create_client() as client:
            resp = await client.get("/v1/user/detail", headers=self._headers(session))
        payload = self._payload(resp)
        return BrokerProfile(broker_user_id=str(payload.get("ucc") or ""))

    async def fetch_holdings(
        self, session: BrokerSession, client: httpx.AsyncClient
    ) -> list[BrokerHolding]:
        resp = await client.get("/v1/holdings/user", headers=self._headers(session))
        rows = self._payload(resp).get("holdings") or []
        holdings = [h for h in map(self._normalize_holding, rows) if h.quantity != 0]
        prices = await self._ltp(
            session, client, "CASH", [f"NSE_{h.identity.tradingsymbol}" for h in holdings]
        )
        return [
            h.model_copy(update={"last_price": prices.get(f"NSE_{h.identity.tradingsymbol}")})
            for h in holdings
        ]

    async def fetch_positions(
        self, session: BrokerSession, client: httpx.AsyncClient
    ) -> list[BrokerPosition]:
        positions: list[BrokerPosition] = []
        for segment in ("CASH", "FNO"):
            resp = await client.get(
                "/v1/positions/user", params={"segment": segment}, headers=self._headers(session)
            )
            rows = self._payload(resp).get("positions") or []
            open_rows = [row for row in rows if to_decimal(row.get("quantity") or 0) != 0]
            prices = await self._ltp(
                session, client, segment, [_ltp_key(row) for row in open_rows]
            )
            positions.extend(
                self._normalize_position(row, segment).model_copy(
                    update={"last_price": prices.get(_ltp_key(row))}
                )
                for row in open_rows
            )
        return positions

    async def _ltp(
        self, session: BrokerSession, client: httpx.AsyncClient, segment: str, keys: list[str]
    ) -> dict[str, Decimal]:
        prices: dict[str, Decimal] = {}
        unique = [key for key in dict.fromkeys(keys) if not key.endswith("_")]
        for start in range(0, len(unique), _LTP_BATCH):
            try:
                resp = await client.get(
                    "/v1/live-data/ltp",
                    params={
                        "segment": segment,
                        "exchange_symbols": ",".join(unique[start : start + _LTP_BATCH]),
                    },
                    headers=self._headers(session),
                )
                payload = self._payload(resp)
            except (BrokerError, httpx.HTTPError, ValueError):
                return prices  # plan without live data, or transient: keep other price sources
            for key, value in payload.items():
                if isinstance(value, int | float | str) and value not in ("", None):
                    prices[key] = to_decimal(value)
        return prices

    def _headers(self, session: BrokerSession) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "Authorization": f"Bearer {session.access_token}",
            "X-API-VERSION": "1.0",
        }

    def _payload(self, resp: httpx.Response) -> dict[str, Any]:
        self._raise_for_status(resp)
        body = resp.json()
        if body.get("status") != "SUCCESS":
            raise BrokerError(f"Groww request failed: {_error_message(resp)}", broker=self.broker)
        return body.get("payload") or {}

    def _raise_for_status(self, resp: httpx.Response) -> None:
        if resp.status_code < 400:
            return
        if resp.status_code in (401, 403):
            raise AuthenticationExpiredError(
                f"Groww session expired or not permitted: {_error_message(resp)}",
                broker=self.broker,
            )
        if resp.status_code == 429:
            raise RateLimitError("Groww rate limit reached.", broker=self.broker)
        if resp.status_code >= 500:
            raise BrokerConnectionError("Groww is temporarily unavailable.", broker=self.broker)
        raise BrokerError(
            f"Groww request failed ({resp.status_code}): {_error_message(resp)}",
            broker=self.broker,
        )

    @staticmethod
    def _normalize_holding(row: dict[str, Any]) -> BrokerHolding:
        symbol = str(row.get("trading_symbol") or "")
        return BrokerHolding(
            identity=SecurityIdentity(
                instrument_type=InstrumentType.EQUITY,
                isin=row.get("isin") or None,
                exchange=Exchange.NSE,
                tradingsymbol=symbol,
            ),
            quantity=to_decimal(row.get("quantity") or 0),
            average_cost=to_decimal(row.get("average_price") or 0),
            broker_symbol=symbol,
        )

    @staticmethod
    def _normalize_position(row: dict[str, Any], segment: str) -> BrokerPosition:
        symbol = str(row.get("trading_symbol") or "")
        raw_exchange = str(row.get("exchange") or "NSE").upper()
        option = _OPTION_SUFFIX.search(symbol) if segment == "FNO" else None
        if segment != "FNO":
            instrument_type, exchange = InstrumentType.EQUITY, Exchange(raw_exchange)
        else:
            instrument_type = InstrumentType.OPTIONS if option else InstrumentType.FUTURES
            exchange = _FNO_EXCHANGE.get(raw_exchange, Exchange.NFO)
        return BrokerPosition(
            identity=SecurityIdentity(
                instrument_type=instrument_type,
                isin=(row.get("symbol_isin") or None) if segment != "FNO" else None,
                exchange=exchange,
                tradingsymbol=symbol,
                option_type=option.group(1) if option else None,
            ),
            quantity=to_decimal(row.get("quantity") or 0),
            average_price=to_decimal(row.get("net_price") or 0),
            product=str(row.get("product") or ""),
            realized_pnl=to_decimal(row.get("realised_pnl") or 0),
        )


def _ltp_key(row: Mapping[str, Any]) -> str:
    return f"{str(row.get('exchange') or 'NSE').upper()}_{row.get('trading_symbol') or ''}"


def _error_message(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:200] or "unknown error"
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict) and error.get("message"):
        return str(error["message"])
    if isinstance(body, dict) and body.get("message"):
        return str(body["message"])
    return "unknown error"


def _next_groww_expiry() -> datetime:
    # Groww access tokens expire daily at 06:00 IST (00:30 UTC).
    now = datetime.now(UTC)
    expiry = now.replace(hour=0, minute=30, second=0, microsecond=0)
    if now >= expiry:
        expiry += timedelta(days=1)
    return expiry
