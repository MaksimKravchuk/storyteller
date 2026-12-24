"""Personal-link sign-in: the login key travels in an HttpOnly cookie and maps to one account (ADR-0028)."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, Request, Response, status
from loguru import logger
from sqlalchemy.exc import SQLAlchemyError

from config import Config
from db.repository import GameRepository
from defaults.entitlements import DEFAULT_USER_PLAN, normalize_user_plan

LOGIN_COOKIE = "login_key"
_LOGIN_MAX_AGE_SECONDS = 365 * 24 * 60 * 60


@dataclass(frozen=True)
class AuthenticatedUser:
    """Local account metadata for a signed-in beta user."""

    account_id: str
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


def is_auth_required(cfg: Config) -> bool:
    """Return True only when the explicit beta auth flag is enabled."""
    return cfg.beta_auth_required is True


def set_login_cookie(response: Response, login_key: str) -> None:
    """Remember the login key in the browser that gets this response."""
    response.set_cookie(
        LOGIN_COOKIE, login_key, max_age=_LOGIN_MAX_AGE_SECONDS, httponly=True, secure=True, samesite="lax"
    )


async def user_for_login_key(login_key: str, repo: GameRepository) -> AuthenticatedUser:
    """Return the account behind a personal login key, or raise 401 when the key is unknown or revoked."""
    try:
        account = await repo.accounts.get_by_login_key(login_key)
    except SQLAlchemyError as exc:
        # A transient DB fault answers a retryable 503, not a 500 or a misleading sign-out.
        logger.warning("Account-store query failed in auth gate: {}", type(exc).__name__)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Account service temporarily unavailable") from exc
    if account is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "This link no longer works. Ask for a new one.")
    return AuthenticatedUser(
        account_id=str(account["id"]),
        email=str(account["email"]),
        plan=normalize_user_plan(account["plan"]),
        is_admin=bool(account["is_admin"]),
        mature_content=bool(account["mature_content"]),
    )


async def get_current_user(request: Request, repo: GameRepository) -> AuthenticatedUser:
    """Authenticate the request by its login cookie."""
    login_key = request.cookies.get(LOGIN_COOKIE)
    if not login_key:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Open your personal link to sign in.")
    return await user_for_login_key(login_key, repo)
