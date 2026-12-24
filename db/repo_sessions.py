"""Session lifecycle: each started game gets its own ``sessions`` row."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from db._rows import fetch_first
from db.tables import sessions


class SessionStore:
    """Async session lifecycle operations backed by the ``sessions`` table.

    Timestamps use the wall clock: ``now()`` is the transaction start, so rows written in one
    transaction would tie and break the newest-first ordering.
    """

    def __init__(self, db_session: AsyncSession) -> None:
        self._session = db_session

    async def get_latest_web(self, web_player_id: str) -> dict[str, Any] | None:
        """Return the most recent non-archived session row for a web player, or None."""
        stmt = (
            select(sessions)
            .where(sessions.c.web_player_id == web_player_id, sessions.c.archived_at.is_(None))
            .order_by(sessions.c.created_at.desc(), sessions.c.id.desc())
            .limit(1)
        )
        return await fetch_first(self._session, stmt)

    async def create_web(self, web_player_id: str) -> dict[str, Any]:
        """Insert a fresh session row for a web player and return it."""
        stmt = insert(sessions).values(
            id=str(uuid.uuid4()),
            created_at=func.clock_timestamp(),
            updated_at=func.clock_timestamp(),
            web_player_id=web_player_id,
        )
        created = await self._session.execute(stmt.returning(sessions))
        return dict(created.mappings().one())

    async def count_active_web(self, web_player_id: str) -> int:
        """Count active, non-archived web games for a player."""
        stmt = (
            select(func.count())
            .select_from(sessions)
            .where(
                sessions.c.web_player_id == web_player_id,
                sessions.c.archived_at.is_(None),
                sessions.c.state == "playing",
            )
        )
        return (await self._session.execute(stmt)).scalar_one()

    async def archive(self, session_id: str) -> None:
        """Soft-delete a session row by id (e.g. a game start that failed)."""
        stmt = (
            update(sessions)
            .where(sessions.c.id == session_id)
            .values(archived_at=func.clock_timestamp(), updated_at=func.clock_timestamp())
        )
        await self._session.execute(stmt)

    async def update(self, session_id: str, *, state: str | None = None, language: str | None = None) -> None:
        """Update session fields (state and/or language)."""
        changes: dict[str, Any] = {}
        if state is not None:
            changes["state"] = state
        if language is not None:
            changes["language"] = language
        if not changes:
            return
        stmt = update(sessions).where(sessions.c.id == session_id)
        await self._session.execute(stmt.values(updated_at=func.clock_timestamp(), **changes))
