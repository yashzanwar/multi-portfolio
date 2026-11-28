"""Account lifecycle: connect, reconnect, rename, status, session decryption."""

import secrets as stdlib_secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.brokers.base import BrokerAdapter, BrokerHolding, BrokerPosition, BrokerSession
from app.brokers.errors import AuthenticationExpiredError
from app.db.models import Account, BrokerInstrument, SecurityRow
from app.portfolio.models import BrokerName
from app.security.secrets import decrypt, encrypt, mask_account_id


@dataclass(frozen=True)
class PendingAuthorization:
    broker: str
    expires_at: datetime
    adapter: BrokerAdapter | None = None
    api_credentials: tuple[str, str] | None = None
    account_id: str | None = None


# Single-use, expiring OAuth state (CSRF defence on the callback).
_pending_states: dict[str, PendingAuthorization] = {}


def issue_state(
    broker: str,
    *,
    adapter: BrokerAdapter | None = None,
    api_credentials: tuple[str, str] | None = None,
    account_id: str | None = None,
    ttl_seconds: int = 600,
) -> str:
    now = datetime.now(UTC)
    expired_states = [
        pending_state
        for pending_state, pending in _pending_states.items()
        if pending.expires_at <= now
    ]
    for expired_state in expired_states:
        _pending_states.pop(expired_state, None)
    state = stdlib_secrets.token_urlsafe(32)
    _pending_states[state] = PendingAuthorization(
        broker=broker,
        expires_at=now + timedelta(seconds=ttl_seconds),
        adapter=adapter,
        api_credentials=api_credentials,
        account_id=account_id,
    )
    return state


def consume_state(state: str) -> PendingAuthorization | None:
    """Single-use: a state is valid once and only before its TTL."""
    pending = _pending_states.pop(state, None)
    if pending is None or datetime.now(UTC) >= pending.expires_at:
        return None
    return pending


def session_needs_reconnect(account: Account) -> bool:
    if not account.enabled or account.status == "disabled" or account.token_expires_at is None:
        return False
    expires_at = account.token_expires_at.replace(tzinfo=UTC)
    return expires_at <= datetime.now(UTC)


def can_feed_prices(account: Account) -> bool:
    """Angel One runs the price feed even when switched off, while its session is valid."""
    if account.broker != "angel_one" or account.token_expires_at is None:
        return False
    if account.enabled and account.status != "connected":
        return False
    return account.token_expires_at.replace(tzinfo=UTC) > datetime.now(UTC)


def store_session(account: Account, session: BrokerSession) -> None:
    account.access_token_encrypted = encrypt(session.access_token)
    account.refresh_token_encrypted = (
        encrypt(session.refresh_token) if session.refresh_token else None
    )
    account.feed_token_encrypted = encrypt(session.feed_token) if session.feed_token else None
    account.token_expires_at = session.expires_at
    if session.broker_user_id:
        account.masked_account_id = mask_account_id(session.broker_user_id)
    account.status = "connected" if account.enabled else "disabled"


def decrypt_session(account: Account) -> BrokerSession:
    if not account.access_token_encrypted:
        raise AuthenticationExpiredError(
            f"{account.nickname} is not connected.", broker=account.broker
        )
    if account.token_expires_at and account.token_expires_at.replace(tzinfo=UTC) < datetime.now(
        UTC
    ):
        raise AuthenticationExpiredError(
            f"{account.nickname}'s session expired. Reconnect to continue.", broker=account.broker
        )
    return BrokerSession(
        access_token=decrypt(account.access_token_encrypted),
        refresh_token=decrypt(account.refresh_token_encrypted)
        if account.refresh_token_encrypted
        else None,
        feed_token=decrypt(account.feed_token_encrypted) if account.feed_token_encrypted else None,
        expires_at=account.token_expires_at,
    )


async def resolve_security_id(
    db: AsyncSession, broker: BrokerName, row: BrokerHolding | BrokerPosition
) -> str:
    """Find or create the canonical SecurityRow for a broker row, plus the
    broker->security instrument mapping. Callers persist accounts sequentially,
    so find-or-create is race-free."""
    identity = row.identity
    symbol_stmt = select(SecurityRow).where(
        SecurityRow.instrument_type == identity.instrument_type.value,
        SecurityRow.tradingsymbol == identity.tradingsymbol,
        SecurityRow.exchange == identity.exchange.value,
    ).order_by(SecurityRow.isin.is_(None), SecurityRow.id)
    if identity.isin:
        security = (
            await db.execute(
                select(SecurityRow).where(
                    SecurityRow.isin == identity.isin,
                    SecurityRow.instrument_type == identity.instrument_type.value,
                )
            )
        ).scalars().first()
        if security is None:
            security = (await db.execute(symbol_stmt)).scalars().first()
            if security is not None and security.isin is None:
                security.isin = identity.isin
    else:
        security = (await db.execute(symbol_stmt)).scalars().first()
    if security is None:
        security = SecurityRow(
            isin=identity.isin,
            instrument_type=identity.instrument_type.value,
            tradingsymbol=identity.tradingsymbol,
            exchange=identity.exchange.value,
            expiry=identity.expiry,
            strike=identity.strike,
            option_type=identity.option_type,
        )
        db.add(security)
        await db.flush()

    if isinstance(row, BrokerHolding) and row.instrument_token:
        existing = (
            await db.execute(
                select(BrokerInstrument).where(
                    BrokerInstrument.broker == broker.value,
                    BrokerInstrument.broker_symbol == row.broker_symbol,
                    BrokerInstrument.exchange == identity.exchange.value,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            db.add(
                BrokerInstrument(
                    broker=broker.value,
                    broker_symbol=row.broker_symbol,
                    exchange=identity.exchange.value,
                    instrument_token=row.instrument_token,
                    security_id=security.id,
                )
            )
            await db.flush()
    return security.id
