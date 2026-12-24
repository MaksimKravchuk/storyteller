"""Beta-access persistence: accounts, admin-managed invites, and in-app feedback.

``normalize_email`` is the single email normalization shared by account
creation, invite lookups, and admin invite management.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from db import tables as tbl
from db._rows import fetch_first, fetch_rows
from db.tables import accounts, beta_invites
from defaults.entitlements import DEFAULT_USER_PLAN

_INVITED = "invited"
_ACCEPTED = "accepted"
_FEEDBACK_DEFAULT_LIMIT = 200
_FEEDBACK_MAX_LIMIT = 1000


def normalize_email(email: str) -> str:
    return email.strip().lower()


async def _invite_by_email(session: AsyncSession, email: str) -> dict[str, Any] | None:
    return await fetch_first(session, select(beta_invites).where(beta_invites.c.email == normalize_email(email)))


class AccountStore:
    """Persistence operations for Supabase-authenticated beta accounts."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_supabase_user_id(self, supabase_user_id: str) -> dict[str, Any] | None:
        stmt = select(accounts).where(accounts.c.supabase_user_id == supabase_user_id)
        return await fetch_first(self._session, stmt)

    async def get_or_create_for_invited_user(self, supabase_user_id: str, email: str) -> dict[str, Any]:
        """Return the existing account, or create one and mark its invite accepted."""
        existing = await self.get_by_supabase_user_id(supabase_user_id)
        if existing is not None:
            return existing
        normalized = normalize_email(email)
        created = await self._session.execute(
            insert(accounts)
            .values(supabase_user_id=supabase_user_id, email=normalized, plan=DEFAULT_USER_PLAN)
            .returning(accounts)
        )
        await self._session.execute(
            update(beta_invites)
            .where(beta_invites.c.email == normalized, beta_invites.c.status == _INVITED)
            .values(status=_ACCEPTED, accepted_at=func.now())
        )
        return dict(created.mappings().one())

    async def set_mature_content(self, account_id: str, enabled: bool) -> None:
        """Store the account's 18+ opt-in (violence and sexual content pass moderation)."""
        stmt = update(accounts).where(accounts.c.id == account_id)
        await self._session.execute(stmt.values(mature_content=enabled, updated_at=func.now()))

    async def is_email_invited(self, email: str) -> bool:
        """Return True when the normalized email has a non-revoked invite."""
        invite = await _invite_by_email(self._session, email)
        return invite is not None and invite["status"] in {_INVITED, _ACCEPTED}


class BetaInviteStore:
    """Persistence operations for admin-managed beta invites."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert_invite(self, email: str, invited_by: str | None = None) -> dict[str, Any]:
        """Create or re-enable an invite; an already accepted one is returned untouched."""
        normalized = normalize_email(email)
        existing = await _invite_by_email(self._session, normalized)
        if existing and existing["status"] == _ACCEPTED:
            return existing
        changes: dict[str, Any] = {"status": _INVITED, "accepted_at": None, "invited_at": func.clock_timestamp()}
        if invited_by is not None:
            changes["invited_by"] = invited_by
        if existing:
            stmt = update(beta_invites).where(beta_invites.c.email == normalized).values(**changes)
        else:
            stmt = insert(beta_invites).values(email=normalized, **changes)
        saved = await self._session.execute(stmt.returning(beta_invites))
        return dict(saved.mappings().one())

    async def list_invites(self) -> list[dict[str, Any]]:
        """Return beta invites newest first, each with its newest matching ``account_id``."""
        # ``id`` breaks the tie between accounts created in one transaction (identical ``now()``).
        newest_account_id = (
            select(accounts.c.id)
            .where(func.lower(accounts.c.email) == beta_invites.c.email)
            .order_by(accounts.c.created_at.desc(), accounts.c.id.desc())
            .limit(1)
            .correlate(beta_invites)
            .scalar_subquery()
            .label("account_id")
        )
        stmt = select(beta_invites, newest_account_id)
        return await fetch_rows(
            self._session, stmt.order_by(beta_invites.c.invited_at.desc(), beta_invites.c.created_at.desc())
        )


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
