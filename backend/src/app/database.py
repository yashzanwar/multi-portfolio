"""Database engine, session factory, and the Decimal persistence type.

SQLite silently degrades Numeric to float; DecimalString stores money as TEXT
and always returns Decimal, keeping cost bases exact across restarts.
"""

from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

from sqlalchemy import Dialect, String
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeDecorator

from app.config import get_settings


class DecimalString(TypeDecorator[Decimal]):
    """Persist Decimal as TEXT so SQLite never coerces money through float."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value: Decimal | None, dialect: Dialect) -> str | None:
        return None if value is None else str(value)

    def process_result_value(self, value: Any, dialect: Dialect) -> Decimal | None:
        return None if value is None else Decimal(str(value))


class Base(DeclarativeBase):
    pass


_engine = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def init_engine(database_url: str | None = None) -> None:
    global _engine, _session_factory
    url = database_url or get_settings().database_url
    _engine = create_async_engine(url, echo=False)
    _session_factory = async_sessionmaker(_engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    if _session_factory is None:
        init_engine()
    if _session_factory is None:  # pragma: no cover - init_engine always sets it
        raise RuntimeError("database not initialized")
    async with _session_factory() as session:
        yield session


async def create_all() -> None:
    """Dev convenience; production schema changes go through Alembic."""
    if _engine is None:
        init_engine()
    if _engine is None:  # pragma: no cover
        raise RuntimeError("database not initialized")
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
