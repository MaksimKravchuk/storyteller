"""Beta-access persistence: accounts with their personal login links, and in-app feedback."""

from __future__ import annotations

import hashlib
import secrets
from typing import Any

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from db import tables as tbl
from db._rows import fetch_first, fetch_rows
from db.tables import accounts
from defaults.entitlements import DEFAULT_USER_PLAN, USER_PLAN_ADMIN

_FEEDBACK_DEFAULT_LIMIT = 200
_FEEDBACK_MAX_LIMIT = 1000


def _hash_login_key(login_key: str) -> str:
    """Hash a login key for storage; a plain SHA-256 is enough because the key is 256 random bits."""
    return hashlib.sha256(login_key.encode()).hexdigest()


class AccountStore:
    """Persistence operations for player accounts and their personal login keys."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_login_key(self, login_key: str) -> dict[str, Any] | None:
        stmt = select(accounts).where(accounts.c.login_key_hash == _hash_login_key(login_key))
        return await fetch_first(self._session, stmt)

    async def get_or_create(self, email: str) -> str:
        """Return the id of the newest account with this email, creating the account if there is none."""
        normalized = email.strip().lower()
        stmt = select(accounts.c.id).where(func.lower(accounts.c.email) == normalized)
        existing = await fetch_first(self._session, stmt.order_by(accounts.c.created_at.desc(), accounts.c.id.desc()))
        if existing is not None:
            return str(existing["id"])
        created = await self._session.execute(
            insert(accounts).values(email=normalized, plan=DEFAULT_USER_PLAN).returning(accounts.c.id)
        )
        return str(created.scalar_one())

    async def issue_login_key(self, account_id: str) -> str | None:
        """Replace the account's login key and return the new one, readable only now; None for an unknown account."""
        login_key = secrets.token_urlsafe(32)
        return login_key if await self._update(account_id, login_key_hash=_hash_login_key(login_key)) else None

    async def revoke_login_key(self, account_id: str) -> bool:
        """Sign the account out everywhere until it gets a new key; False for an unknown account."""
        return await self._update(account_id, login_key_hash=None)

    async def grant_admin(self, account_id: str) -> None:
        """Open the admin dashboard to the account and lift its play quotas."""
        await self._update(account_id, is_admin=True, plan=USER_PLAN_ADMIN)

    async def set_mature_content(self, account_id: str, enabled: bool) -> None:
        """Store the account's 18+ opt-in (violence and sexual content pass moderation)."""
        await self._update(account_id, mature_content=enabled)

    async def _update(self, account_id: str, **changes: Any) -> bool:
        stmt = update(accounts).where(accounts.c.id == account_id).values(**changes, updated_at=func.now())
        updated = await self._session.execute(stmt.returning(accounts.c.id))
        return updated.first() is not None


class FeedbackStore:
    """Persistence operations for in-app beta feedback."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, user_id: str, user_email: str | None, game_id: str, category: str, message: str) -> str:
        """Store one feedback item with the current turn number when available."""
        turn_count = select(tbl.game_states.c.turn_count).where(tbl.game_states.c.id == game_id)
        stmt = (
            insert(tbl.beta_feedback)
            .values(
                user_id=user_id,
                user_email=user_email,
                game_id=game_id,
                turn_number=(await self._session.execute(turn_count)).scalar(),
                category=category,
                message=message,
            )
            .returning(tbl.beta_feedback.c.id)
        )
        return str((await self._session.execute(stmt)).scalar_one())

    async def list_recent(self, limit: int = _FEEDBACK_DEFAULT_LIMIT) -> list[dict[str, Any]]:
        """Return recent feedback; ``account_email`` is joined live, ``user_email`` is the orphan fallback."""
        stmt = (
            select(
                tbl.beta_feedback,
                tbl.sessions.c.id.label("session_id"),
                tbl.settings.c.name.label("setting"),
                accounts.c.email.label("account_email"),
            )
            .join(tbl.game_states, tbl.game_states.c.id == tbl.beta_feedback.c.game_id)
            .join(tbl.sessions, tbl.sessions.c.id == tbl.game_states.c.session_id)
            .outerjoin(tbl.settings, tbl.settings.c.game_state_id == tbl.game_states.c.id)
            .outerjoin(accounts, accounts.c.id == tbl.beta_feedback.c.user_id)
            .order_by(tbl.beta_feedback.c.created_at.desc(), tbl.beta_feedback.c.id.desc())
            .limit(max(1, min(limit, _FEEDBACK_MAX_LIMIT)))
        )
        return await fetch_rows(self._session, stmt)
