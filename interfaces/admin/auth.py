"""Admin dashboard auth: the API is gated by the account admin role, not a shared token."""

from __future__ import annotations

from fastapi import HTTPException, Request

from interfaces.admin import route_helpers as helpers
from interfaces.web.auth import get_current_user, is_auth_required


async def require_admin(request: Request) -> None:
    """Raise 401/403 unless auth is off (local dev) or the login cookie belongs to an admin account."""
    if not is_auth_required(helpers.get_cfg(request)):
        return
    async with helpers.open_repo(request) as repo:
        user = await get_current_user(request, repo)
    if not user.is_admin:
        raise HTTPException(403, "Admin role required")
    request.state.admin_account_id = user.account_id
