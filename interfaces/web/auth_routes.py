"""Auth and public browser-config routes for the player web UI."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel

from interfaces.web.auth import LOGIN_COOKIE, AuthenticatedUser, get_current_user, user_for_login_key
from interfaces.web.deps import CfgDep, RepoDep
from interfaces.web.service_poster import posters_available

router = APIRouter()

_LOGIN_MAX_AGE_SECONDS = 365 * 24 * 60 * 60


async def current_user(request: Request, repo: RepoDep) -> AuthenticatedUser:
    """FastAPI wrapper for the current authenticated beta user."""
    return await get_current_user(request, repo)


CurrentUserDep = Annotated[AuthenticatedUser, Depends(current_user)]


@router.get("/api/config/public")
async def get_public_config(cfg: CfgDep) -> dict[str, bool]:
    """Return public browser config."""
    return {
        "beta_auth_required": cfg.beta_auth_required,
        "poster_images_enabled": posters_available(cfg),
    }


class LoginRequest(BaseModel):
    """Body of ``POST /api/login``: the key from a personal link."""

    login_key: str


@router.post("/api/login", status_code=status.HTTP_204_NO_CONTENT)
async def login(body: LoginRequest, response: Response, repo: RepoDep) -> None:
    """Remember a valid personal login key in this browser."""
    await user_for_login_key(body.login_key, repo)
    response.set_cookie(
        LOGIN_COOKIE, body.login_key, max_age=_LOGIN_MAX_AGE_SECONDS, httponly=True, secure=True, samesite="lax"
    )


@router.post("/api/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response) -> None:
    """Forget the login key in this browser; the personal link itself keeps working."""
    response.delete_cookie(LOGIN_COOKIE, httponly=True, secure=True, samesite="lax")


class PreferencesUpdate(BaseModel):
    """Body of ``PUT /api/me/preferences``."""

    mature_content: bool


@router.get("/api/me")
async def get_me(user: CurrentUserDep) -> dict[str, str | bool]:
    """Return the current authenticated beta account metadata."""
    return _me(user, user.mature_content)


@router.put("/api/me/preferences")
async def put_preferences(body: PreferencesUpdate, user: CurrentUserDep, repo: RepoDep) -> dict[str, str | bool]:
    """Store the account's 18+ switch; it applies from the next turn on."""
    await repo.accounts.set_mature_content(user.account_id, body.mature_content)
    return _me(user, body.mature_content)


def _me(user: AuthenticatedUser, mature_content: bool) -> dict[str, str | bool]:
    return {
        "account_id": user.account_id,
        "email": user.email,
        "plan": user.plan,
        "is_admin": user.is_admin,
        "mature_content": mature_content,
    }
