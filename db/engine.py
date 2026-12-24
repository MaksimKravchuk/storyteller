"""Async SQLAlchemy engine and session factory."""

from __future__ import annotations

import ssl
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import sqlalchemy.ext.asyncio as sa_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

# Fly's Postgres proxy drops idle connections and cancelled requests can return broken ones to the pool;
# ``pool_pre_ping`` + ``pool_recycle`` keep the next request from 500ing on a dead connection.
_POOL_RECYCLE_SECONDS = 1800


def _adapt_url_for_asyncpg(database_url: str) -> tuple[str, dict[str, Any]]:
    """Strip ``sslmode`` query param and return ``(clean_url, connect_args)``.

    asyncpg does not accept the libpq ``sslmode`` query parameter — it uses
    the ``ssl`` keyword instead.  This converts URLs produced by managed
    Postgres providers (Fly, Supabase, etc.) so they work with asyncpg.
    """
    parsed = urlparse(database_url)
    query = {key: found[0] for key, found in parse_qs(parsed.query).items()}
    sslmode = query.pop("sslmode", None)
    scheme = "postgresql+asyncpg" if parsed.scheme in ("postgres", "postgresql") else parsed.scheme
    clean_url = urlunparse(parsed._replace(scheme=scheme, query=urlencode(query)))
    connect_args: dict[str, Any] = {}
    if sslmode in {"prefer", "require", "verify-ca", "verify-full"}:
        connect_args["ssl"] = ssl.create_default_context()
    elif sslmode in {"disable", "allow"}:
        connect_args["ssl"] = False
    return clean_url, connect_args


def create_async_engine(database_url: str) -> AsyncEngine:
    """Create an async SQLAlchemy engine with pooled-connection liveness checks."""
    url, connect_args = _adapt_url_for_asyncpg(database_url)
    return sa_asyncio.create_async_engine(
        url,
        echo=False,
        connect_args=connect_args,
        pool_pre_ping=True,
        pool_recycle=_POOL_RECYCLE_SECONDS,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create an async session factory bound to the given engine."""
    return async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def get_db(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncSession, None]:
    """Yield an async DB session, committing on success or rolling back on error."""
    async with session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        else:
            await session.commit()
