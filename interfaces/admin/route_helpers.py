"""Shared helpers for admin route handlers."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any, TypeVar

from fastapi import Request
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import JSONResponse

from config import Config
from db.engine import get_db
from db.repository import GameRepository
from interfaces.web import deps

_HTTP_BAD_REQUEST = 400
_SESSION_ID_PARAM = "id"
_BodyT = TypeVar("_BodyT", bound=BaseModel)


def _resolve(request: Request, dependency: Any) -> Any:
    """Call a web ``deps`` provider, honouring ``app.dependency_overrides`` (tests)."""
    return request.app.dependency_overrides.get(dependency, dependency)()


def get_cfg(request: Request) -> Config:
    """Return the process-wide ``Config`` shared with the player web UI."""
    return _resolve(request, deps.get_cfg)


@asynccontextmanager
async def open_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield a fresh DB session from the web app's session factory."""
    async with get_db(_resolve(request, deps.get_session_factory)) as db:
        yield db


@asynccontextmanager
async def open_repo(request: Request) -> AsyncIterator[GameRepository]:
    """Yield a GameRepository bound to a fresh DB session."""
    async with open_session(request) as db:
        yield GameRepository(db)


@asynccontextmanager
async def session_scope(request: Request) -> AsyncIterator[tuple[str, GameRepository]]:
    """Yield ``(session_id, repo)`` — the request's session_id plus a fresh repo."""
    session_id = request.path_params[_SESSION_ID_PARAM]
    async with open_repo(request) as repo:
        yield session_id, repo


def optional_int_param(request: Request, name: str) -> int | None:
    """Return query param ``name`` as an int, or ``None`` when absent or empty (bad ints raise ``ValueError``)."""
    raw_value = request.query_params.get(name)
    return int(raw_value) if raw_value else None


def error_response(message: str, status: int) -> JSONResponse:
    """Return the admin API's ``{"error": message}`` payload with ``status``."""
    return JSONResponse({"error": message}, status_code=status)


async def parse_body(
    request: Request,
    model: type[_BodyT],
    describe_invalid: Callable[[str], str],
) -> _BodyT | JSONResponse:
    """Validate a JSON-object body against ``model``, or return a 400 naming the first bad field."""
    try:
        payload = await request.json()
    except json.JSONDecodeError:
        return error_response("invalid JSON body", _HTTP_BAD_REQUEST)
    if not isinstance(payload, dict):
        return error_response("body must be a JSON object", _HTTP_BAD_REQUEST)
    try:
        return model.model_validate(payload)
    except ValidationError as exc:
        first_invalid_field = str(exc.errors()[0]["loc"][0])
        return error_response(describe_invalid(first_invalid_field), _HTTP_BAD_REQUEST)
