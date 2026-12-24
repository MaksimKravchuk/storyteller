"""Supabase Auth helpers and beta invite gate dependencies."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, TypeVar

import jwt as pyjwt
from fastapi import HTTPException, Request, status
from jwt import PyJWKClient
from loguru import logger
from sqlalchemy.exc import SQLAlchemyError

from config import Config
from db.repository import GameRepository
from defaults.entitlements import DEFAULT_USER_PLAN, normalize_user_plan

_BEARER_PREFIX = "Bearer "
_ReplyT = TypeVar("_ReplyT")


@dataclass(frozen=True)
class SupabaseClaims:
    """Minimal verified claims needed by the beta gate."""

    sub: str
    email: str


@dataclass(frozen=True)
class AuthenticatedUser:
    """Local account metadata for an authenticated beta user."""

    account_id: str
    supabase_user_id: str
    email: str
    plan: str
    is_admin: bool
    mature_content: bool = False


@dataclass(frozen=True)
class PlayerFeedbackContext:
    """Player identity attached to beta feedback submissions."""

    player_id: str
    email: str | None
    plan: str = DEFAULT_USER_PLAN
    mature_content: bool = False


async def _guard_account_query(query: Awaitable[_ReplyT]) -> _ReplyT:
    """Await an account-store query, answering a retryable 503 instead of a 500 on a transient DB fault."""
    try:
        return await query
    except SQLAlchemyError as exc:
        logger.warning("Account-store query failed in auth gate: {}", type(exc).__name__)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Account service temporarily unavailable") from exc


def is_auth_required(cfg: Config) -> bool:
    """Return True only when the explicit beta auth flag is enabled."""
    return cfg.beta_auth_required is True


async def verify_supabase_token(token: str, cfg: Config) -> SupabaseClaims:
    """Verify a Supabase JWT and return the claims needed by the beta gate."""
    if not cfg.supabase_jwks_url:
        raise ValueError("Supabase JWKS URL is not configured")
    payload = await asyncio.to_thread(_decode_supabase_payload, token, cfg)
    sub = str(payload.get("sub") or "")
    email = str(payload.get("email") or "")
    if not sub or not email:
        raise ValueError("Supabase token is missing sub or email")
    return SupabaseClaims(sub=sub, email=email)


async def get_current_user(request: Request, cfg: Config, repo: GameRepository) -> AuthenticatedUser:
    """Authenticate the request and enforce the beta invite gate."""
    token = _bearer_token(request)
    try:
        claims = await verify_supabase_token(token, cfg)
    except Exception as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid authentication token") from exc
    if not claims.email:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Authenticated user email is required")
    if cfg.beta_invite_gate_enabled is not False:
        invited = await _guard_account_query(repo.accounts.is_email_invited(claims.email))
        if not invited:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Invite required")
    account = await _guard_account_query(repo.accounts.get_or_create_for_invited_user(claims.sub, claims.email))
    return AuthenticatedUser(
        account_id=str(account["id"]),
        supabase_user_id=str(account.get("supabase_user_id") or claims.sub),
        email=str(account.get("email") or claims.email).strip().lower(),
        plan=normalize_user_plan(account.get("plan")),
        is_admin=bool(account.get("is_admin")),
        mature_content=bool(account.get("mature_content")),
    )


def _decode_supabase_payload(token: str, cfg: Config) -> Mapping[str, Any]:
    client = _get_supabase_jwks_client(str(cfg.supabase_jwks_url))
    signing_key = client.get_signing_key_from_jwt(token)
    return pyjwt.decode(
        token,
        signing_key.key,
        algorithms=["RS256", "ES256"],
        audience=cfg.supabase_jwt_audience or None,
        issuer=cfg.supabase_jwt_issuer,
        options={"verify_aud": bool(cfg.supabase_jwt_audience)},
    )


@lru_cache(maxsize=8)
def _get_supabase_jwks_client(jwks_url: str) -> PyJWKClient:
    """Return a process-lifetime cached JWKS client with bounded network fetches."""
    return PyJWKClient(jwks_url, cache_keys=True, cache_jwk_set=True, lifespan=300, timeout=5.0)


def _bearer_token(request: Request) -> str:
    header = request.headers.get("authorization")
    if not header:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Authentication required")
    token = header.removeprefix(_BEARER_PREFIX).strip()
    if not header.startswith(_BEARER_PREFIX) or not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Malformed Authorization header")
    return token
