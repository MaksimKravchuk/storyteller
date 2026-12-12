"""Beta-access persistence: accounts, admin-managed invites, and in-app feedback.

``normalize_email`` is the single email normalization shared by account
creation, invite lookups, and admin invite management.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from sqlalchemy import Select, desc, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from db import tables as tbl
from db.tables import accounts, beta_invites
from defaults.entitlements import DEFAULT_USER_PLAN

_COL_STATUS = "status"
_INVITED_STATUS = "invited"
_ACCEPTED_STATUS = "accepted"
_REVOKED_STATUS = "revoked"
_FEEDBACK_DEFAULT_LIMIT = 200
_FEEDBACK_MAX_LIMIT = 1000


class AccountStore:
    """Persistence operations for Supabase-authenticated beta accounts."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_invite_by_email(self, email: str) -> Mapping[str, Any] | None:
        """Return a beta invite by normalized email, if present."""
        normalized = normalize_email(email)
        invite_stmt = select(beta_invites).where(beta_invites.c.email == normalized)
        invite_rows = await self._session.execute(invite_stmt)
        return cast("Mapping[str, Any] | None", invite_rows.mappings().first())

    async def get_by_supabase_user_id(self, supabase_user_id: str) -> Mapping[str, Any] | None:
        """Return an account by Supabase user id, if present."""
        account_stmt = select(accounts).where(accounts.c.supabase_user_id == str(supabase_user_id))
        account_rows = await self._session.execute(account_stmt)
        return cast("Mapping[str, Any] | None", account_rows.mappings().first())

    async def get_or_create_for_invited_user(self, supabase_user_id: str, email: str) -> Mapping[str, Any]:
        """Return an existing account or create one for an invited Supabase user."""
        existing = await self.get_by_supabase_user_id(supabase_user_id)
        if existing is not None:
            return existing
        normalized = normalize_email(email)
        create_stmt = (
            insert(accounts)
            .values(
                supabase_user_id=str(supabase_user_id),
                email=normalized,
                plan=DEFAULT_USER_PLAN,
            )
            .returning(accounts)
        )
        account_rows = await self._session.execute(create_stmt)
        await _mark_invite_accepted(self._session, normalized)
        return cast("Mapping[str, Any]", account_rows.mappings().one())

    async def set_mature_content(self, account_id: str, enabled: bool) -> None:
        """Store the account's 18+ opt-in (violence and sexual content pass moderation)."""
        stmt = update(accounts).where(accounts.c.id == account_id)
        changes = {"mature_content": enabled, "updated_at": func.now()}
        await self._session.execute(stmt.values(**changes))

    async def is_email_invited(self, email: str) -> bool:
        """Return True when the normalized email has a non-revoked invite."""
        invite = await self.get_invite_by_email(email)
        if invite is None:
            return False
        return invite[_COL_STATUS] in {_INVITED_STATUS, _ACCEPTED_STATUS} and invite[_COL_STATUS] != _REVOKED_STATUS


def normalize_email(email: str) -> str:
    """Normalize email addresses for invite lookups."""
    return email.strip().lower()


async def _mark_invite_accepted(session: AsyncSession, email: str) -> None:
    await session.execute(
        update(beta_invites)
        .where(beta_invites.c.email == email)
        .where(beta_invites.c.status == _INVITED_STATUS)
        .values(status=_ACCEPTED_STATUS, accepted_at=func.now()),
    )


class BetaInviteStore:
    """Persistence operations for admin-managed beta invites."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert_invite(self, email: str, invited_by: str | None = None) -> dict[str, Any]:
        """Create or re-enable a beta invite for a normalized email address."""
        normalized = normalize_email(email)
        existing = await self._get_invite(normalized)
        if existing:
            if existing[_COL_STATUS] == _ACCEPTED_STATUS:
                return existing
            return await self._reinvite(normalized, invited_by)
        return await self._create_invite(normalized, invited_by)

    async def list_invites(self) -> list[dict[str, Any]]:
        """Return beta invites newest first for admin management.

        Each row carries an ``account_id`` resolved via correlated subquery:
        when multiple accounts share an email (``accounts.email`` is not
        unique), the most-recently-created account wins deterministically.
        """
        stmt = select(beta_invites, _account_id_subquery()).order_by(*_invite_ordering())
        rows = await self._session.execute(stmt)
        return [dict(row) for row in rows.mappings()]

    async def _get_invite(self, email: str) -> dict[str, Any] | None:
        rows = await self._session.execute(_invite_by_email_stmt(email))
        row = rows.mappings().first()
        if row is not None:
            return dict(row)
        return None

    async def _create_invite(self, email: str, invited_by: str | None) -> dict[str, Any]:
        rows = await self._session.execute(_create_invite_stmt(email, invited_by))
        return dict(rows.mappings().one())

    async def _reinvite(self, email: str, invited_by: str | None) -> dict[str, Any]:
        stmt = (
            update(beta_invites)
            .where(beta_invites.c.email == email)
            .values(**_invite_values(invited_by))
            .returning(beta_invites)
        )
        rows = await self._session.execute(stmt)
        return dict(rows.mappings().one())


def _invite_by_email_stmt(email: str) -> Select:
    return select(beta_invites).where(beta_invites.c.email == email)


def _create_invite_stmt(email: str, invited_by: str | None) -> Any:
    payload = _invite_values(invited_by, email=email)
    return insert(beta_invites).values(**payload).returning(beta_invites)


def _invite_ordering() -> tuple[Any, Any]:
    return beta_invites.c.invited_at.desc(), beta_invites.c.created_at.desc()


def _invite_values(invited_by: str | None, *, email: str | None = None) -> dict[str, Any]:
    """Build the values payload shared by insert (with email) and update (without)."""
    payload: dict[str, Any] = {
        _COL_STATUS: _INVITED_STATUS,
        "accepted_at": None,
        "invited_at": func.clock_timestamp(),
    }
    if email is not None:
        payload["email"] = email
    if invited_by is not None:
        payload["invited_by"] = invited_by
    return payload


def _account_id_subquery() -> Any:
    """Most-recently-created account whose lowercased email matches the invite row.

    Sorts by created_at then id so two accounts inserted in the same transaction
    (identical ``func.now()`` timestamps) still resolve deterministically.
    """
    invite_email_match = func.lower(accounts.c.email) == beta_invites.c.email
    candidate = select(accounts.c.id).where(invite_email_match)
    deterministic_order = (accounts.c.created_at.desc(), accounts.c.id.desc())
    newest = candidate.order_by(*deterministic_order).limit(1)
    return newest.correlate(beta_invites).scalar_subquery().label("account_id")


class FeedbackStore:
    """Persistence operations for in-app beta feedback."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        user_id: str,
        user_email: str | None,
        game_id: str,
        category: str,
        message: str,
    ) -> str:
        """Store one feedback item with the current turn number when available."""
        turn_number = await self._turn_number_for_game(game_id)
        stmt = (
            insert(tbl.beta_feedback)
            .values(
                user_id=user_id,
                user_email=user_email,
                game_id=game_id,
                turn_number=turn_number,
                category=category,
                message=message,
            )
            .returning(tbl.beta_feedback.c.id)
        )
        feedback_result = await self._session.execute(stmt)
        return str(feedback_result.scalar_one())

    async def list_recent(self, limit: int = _FEEDBACK_DEFAULT_LIMIT) -> list[dict[str, Any]]:
        """Return recent feedback for admin review.

        ``account_email`` is resolved live via LEFT JOIN ``accounts`` on
        ``user_id`` (D008 prescribes the JOIN-on-demand pattern); the
        denormalized ``user_email`` is preserved as orphan fallback only.
        """
        bounded_limit = max(1, min(limit, _FEEDBACK_MAX_LIMIT))
        stmt = (
            select(
                tbl.beta_feedback.c.id,
                tbl.beta_feedback.c.user_id,
                tbl.beta_feedback.c.user_email,
                tbl.beta_feedback.c.game_id,
                tbl.beta_feedback.c.turn_number,
                tbl.beta_feedback.c.category,
                tbl.beta_feedback.c.message,
                tbl.beta_feedback.c.created_at,
                tbl.sessions.c.id.label("session_id"),
                tbl.settings.c.name.label("setting"),
                tbl.accounts.c.email.label("account_email"),
            )
            .join(tbl.game_states, tbl.game_states.c.id == tbl.beta_feedback.c.game_id)
            .join(tbl.sessions, tbl.sessions.c.id == tbl.game_states.c.session_id)
            .outerjoin(tbl.settings, tbl.settings.c.game_state_id == tbl.game_states.c.id)
            .outerjoin(tbl.accounts, tbl.accounts.c.id == tbl.beta_feedback.c.user_id)
            .order_by(desc(tbl.beta_feedback.c.created_at), desc(tbl.beta_feedback.c.id))
            .limit(bounded_limit)
        )
        feedback_result = await self._session.execute(stmt)
        return [dict(row) for row in feedback_result.mappings().all()]

    async def _turn_number_for_game(self, game_id: str) -> int | None:
        feedback_result = await self._session.execute(_turn_lookup_stmt(game_id))
        row = cast("Mapping[str, Any] | None", feedback_result.mappings().first())
        if row is None:
            return None
        raw_turn = row.get("turn_count")
        return int(raw_turn) if isinstance(raw_turn, int) else None


def _turn_lookup_stmt(game_id: str) -> Select[tuple[int]]:
    """Build the query for a game's current turn count."""
    stmt = select(tbl.game_states.c.turn_count)
    filtered_stmt = stmt.where(tbl.game_states.c.id == game_id)
    return filtered_stmt.limit(1)
