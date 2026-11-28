"""Broker adapter protocol — the containment boundary.

No broker-specific JSON escapes past this layer. Adapters return canonical
broker rows (no account_id; the sync service owns account attribution) and
raise only errors from app.brokers.errors.
"""

import ssl
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from typing import Protocol

import httpx
import truststore
from pydantic import BaseModel, ConfigDict

from app.portfolio.models import BrokerName, SecurityIdentity


def system_ssl_context() -> ssl.SSLContext:
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


class BrokerSession(BaseModel):
    """Decrypted credentials for one broker API session. Never logged."""

    model_config = ConfigDict(frozen=True)

    access_token: str
    refresh_token: str | None = None
    feed_token: str | None = None
    expires_at: datetime | None = None
    broker_user_id: str = ""


class BrokerHolding(BaseModel):
    """Normalized delivery holding as returned by one broker account."""

    model_config = ConfigDict(frozen=True)

    identity: SecurityIdentity
    quantity: Decimal
    average_cost: Decimal
    last_price: Decimal | None = None
    prev_close: Decimal | None = None
    instrument_token: str | None = None
    broker_symbol: str = ""


class BrokerPosition(BaseModel):
    """Normalized open position as returned by one broker account."""

    model_config = ConfigDict(frozen=True)

    identity: SecurityIdentity
    quantity: Decimal
    average_price: Decimal
    last_price: Decimal | None = None
    prev_close: Decimal | None = None
    product: str
    realized_pnl: Decimal = Decimal("0")


class BrokerProfile(BaseModel):
    model_config = ConfigDict(frozen=True)

    broker_user_id: str
    user_name: str = ""


class BrokerAdapter(Protocol):
    broker: BrokerName
    base_url: str

    def create_client(self) -> httpx.AsyncClient: ...

    def login_url(self, state: str) -> str: ...

    async def exchange_token(self, callback_params: Mapping[str, str]) -> BrokerSession: ...

    async def refresh_session(self, session: BrokerSession) -> BrokerSession: ...

    async def fetch_profile(self, session: BrokerSession) -> BrokerProfile: ...

    async def fetch_holdings(
        self, session: BrokerSession, client: httpx.AsyncClient
    ) -> list[BrokerHolding]: ...

    async def fetch_positions(
        self, session: BrokerSession, client: httpx.AsyncClient
    ) -> list[BrokerPosition]: ...
