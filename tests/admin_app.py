"""Test harness: the admin router mounted on a bare FastAPI app, served in-process."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from fastapi import FastAPI

from interfaces.admin.router import router
from interfaces.web import deps


def make_admin_app(cfg: Any = None, factory: Any = None) -> FastAPI:
    """Mount the admin router with config and DB-factory overrides (mocks by default)."""
    app = FastAPI()
    app.include_router(router)
    cfg = cfg or MagicMock()
    factory = factory or MagicMock()
    app.dependency_overrides[deps.get_cfg] = MagicMock(return_value=cfg)
    app.dependency_overrides[deps.get_session_factory] = MagicMock(return_value=factory)
    return app


def admin_client(app: FastAPI) -> httpx.AsyncClient:
    """Async client whose relative URLs resolve under ``/admin``."""
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/admin")


def prime_get_db(mock_get_db: MagicMock) -> AsyncMock:
    """Make a patched ``get_db()`` an async context manager; return the session it yields."""
    db_session = AsyncMock()
    mock_get_db.return_value.__aenter__ = AsyncMock(return_value=db_session)
    mock_get_db.return_value.__aexit__ = AsyncMock(return_value=False)
    return db_session


@contextmanager
def patched_admin_db(repo: Any) -> Iterator[MagicMock]:
    """Patch the admin routes' ``get_db`` (primed) and ``GameRepository`` (returns ``repo``); yield ``get_db``."""
    with (
        patch("interfaces.admin.route_helpers.get_db") as mock_get_db,
        patch("interfaces.admin.route_helpers.GameRepository", return_value=repo),
    ):
        prime_get_db(mock_get_db)
        yield mock_get_db


async def admin_request(repo: Any, method: str, url: str, cfg: Any = None, **kwargs: Any) -> httpx.Response:
    """Send one request to the admin app with the DB patched to serve ``repo``."""
    async with admin_client(make_admin_app(cfg)) as client:
        with patched_admin_db(repo):
            return await client.request(method, url, **kwargs)
