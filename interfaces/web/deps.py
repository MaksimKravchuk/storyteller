"""FastAPI dependencies for the web interface.

Tests override ``get_repo`` (and sometimes ``get_cfg``) via
``app.dependency_overrides`` so they never hit a real database.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.responses import Response

from config import Config, load_config
from db import engine as db_engine
from db.repository import GameRepository
from defaults.entitlements import USER_PLAN_ADMIN
from interfaces.web.auth import PlayerFeedbackContext, get_current_user, is_auth_required

COOKIE_NAME = "web_player_id"
_COOKIE_MAX_AGE_SECONDS = 365 * 24 * 60 * 60


@lru_cache(maxsize=1)
def get_cfg() -> Config:
    """Return the process-wide Config, loading it once."""
    return load_config()


@lru_cache(maxsize=1)
def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return the process-wide async session factory for ``DATABASE_URL``, creating it on first use."""
    return db_engine.create_session_factory(db_engine.create_async_engine(os.environ["DATABASE_URL"]))


async def get_repo() -> AsyncGenerator[GameRepository]:
    """Yield a ``GameRepository`` on a per-request session (commit on success, rollback on error)."""
    async with db_engine.get_db(get_session_factory()) as session:
        yield GameRepository(session)


CfgDep = Annotated[Config, Depends(get_cfg)]
RepoDep = Annotated[GameRepository, Depends(get_repo)]


def get_player_id(request: Request) -> str:
    """Return the ``web_player_id`` stashed on ``request.state`` by :func:`player_id_middleware`."""
    return request.state.web_player_id


async def player_id_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Ensure every request carries a ``web_player_id`` cookie, minting one if absent.

    Runs as middleware so the Set-Cookie header also lands on error responses (e.g. a first-request 404).
    """
    existing = request.cookies.get(COOKIE_NAME)
    request.state.web_player_id = existing or str(uuid.uuid4())
    response = await call_next(request)
    if not existing:
        response.set_cookie(
            key=COOKIE_NAME,
            value=request.state.web_player_id,
            max_age=_COOKIE_MAX_AGE_SECONDS,
            httponly=True,
            samesite="lax",
        )
    return response


async def get_beta_player_id(
    request: Request,
    cfg: CfgDep,
    repo: RepoDep,
    player_id: Annotated[str, Depends(get_player_id)],
) -> str:
    """Return the legacy player id or authenticated account id when beta auth is enabled."""
    return (await get_beta_player_context(request, cfg, repo, player_id)).player_id


async def get_beta_player_context(
    request: Request,
    cfg: CfgDep,
    repo: RepoDep,
    player_id: Annotated[str, Depends(get_player_id)],
) -> PlayerFeedbackContext:
    """Return the signed-in account, or the anonymous cookie player without play quotas when auth is off."""
    if not is_auth_required(cfg):
        return PlayerFeedbackContext(player_id=player_id, email=None, plan=USER_PLAN_ADMIN)
    user = await get_current_user(request, repo)
    return PlayerFeedbackContext(
        player_id=user.account_id,
        email=user.email,
        plan=user.plan,
        mature_content=user.mature_content,
    )
