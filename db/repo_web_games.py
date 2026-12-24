"""Web story library persistence: account-owned games and their posters.

Posters are a deterministic playbill captured after the prologue plus an
optional on-demand illustration (one ``story_posters`` row per session).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from db import tables as tbl


@dataclass(frozen=True)
class PosterImage:
    """A stored poster illustration."""

    image_bytes: bytes
    mime: str


class PosterStore:
    """Async operations on ``story_posters`` (one row per session)."""

    def __init__(self, db_session: AsyncSession) -> None:
        self._session = db_session

    async def save_playbill(self, session_id: str, playbill: dict[str, Any]) -> None:
        """Insert or replace the playbill for a session, keeping any illustration."""
        stmt = insert(tbl.story_posters).values(session_id=session_id, playbill=playbill)
        stmt = stmt.on_conflict_do_update(
            index_elements=[tbl.story_posters.c.session_id],
            set_={"playbill": stmt.excluded.playbill},
        )
        await self._session.execute(stmt)

    async def get_playbill(self, session_id: str) -> tuple[dict[str, Any], bool] | None:
        """Return ``(playbill, has_image)`` without loading image bytes, or None."""
        posters = tbl.story_posters
        has_image = posters.c.image.is_not(None).label("has_image")
        is_session = posters.c.session_id == session_id
        stmt = select(posters.c.playbill, has_image).where(is_session)
        row = (await self._session.execute(stmt)).first()
        if row is None:
            return None
        return dict(row.playbill), bool(row.has_image)

    async def save_image(self, session_id: str, image: PosterImage) -> bool:
        """Attach the story's one illustration; False if it already has one."""
        posters = tbl.story_posters
        stmt = (
            update(posters)
            .where(posters.c.session_id == session_id, posters.c.image.is_(None))
            .values(image=image.image_bytes, image_mime=image.mime, image_created_at=func.clock_timestamp())
            .returning(posters.c.session_id)
        )
        saved = await self._session.execute(stmt)
        return saved.first() is not None

    async def painted_since(self, web_player_id: str, since: datetime) -> int:
        """Count illustrations painted for a web player's stories since ``since``."""
        posters = tbl.story_posters
        stmt = (
            select(func.count())
            .select_from(posters.join(tbl.sessions, tbl.sessions.c.id == posters.c.session_id))
            .where(tbl.sessions.c.web_player_id == web_player_id, posters.c.image_created_at >= since)
        )
        return int((await self._session.execute(stmt)).scalar() or 0)

    async def get_image_for_player(self, web_player_id: str, game_id: str) -> PosterImage | None:
        """Return the illustration of a player's own, non-archived story, or None."""
        posters = tbl.story_posters
        sessions = tbl.sessions
        stmt = (
            select(posters.c.image, posters.c.image_mime)
            .join(sessions, sessions.c.id == posters.c.session_id)
            .join(tbl.game_states, tbl.game_states.c.session_id == sessions.c.id)
            .where(
                sessions.c.web_player_id == web_player_id,
                sessions.c.archived_at.is_(None),
                tbl.game_states.c.id == game_id,
                posters.c.image.is_not(None),
            )
        )
        row = (await self._session.execute(stmt)).first()
        if row is None:
            return None
        return PosterImage(image_bytes=bytes(row.image), mime=str(row.image_mime))


class WebGameStore:
    """Async operations for account-owned web story library rows."""

    def __init__(self, db_session: AsyncSession) -> None:
        self._session = db_session
        self.posters = PosterStore(db_session)

    async def list(self, web_player_id: str) -> list[dict[str, Any]]:
        """Return non-archived web games for one player, newest first, with any poster playbill."""
        posters = tbl.story_posters
        list_stmt = (
            select(
                tbl.sessions.c.id,
                tbl.sessions.c.title,
                tbl.sessions.c.updated_at,
                tbl.game_states.c.id.label("game_id"),
                tbl.game_states.c.turn_count,
                tbl.settings.c.name.label("setting"),
                posters.c.playbill,
                posters.c.image.is_not(None).label("has_poster_image"),
            )
            .join(tbl.game_states, tbl.game_states.c.session_id == tbl.sessions.c.id)
            .join(tbl.settings, tbl.settings.c.game_state_id == tbl.game_states.c.id)
            .outerjoin(posters, posters.c.session_id == tbl.sessions.c.id)
            .where(tbl.sessions.c.web_player_id == web_player_id)
            .where(tbl.sessions.c.archived_at.is_(None))
            .order_by(tbl.sessions.c.updated_at.desc(), tbl.sessions.c.id.desc())
        )
        query_result = await self._session.execute(list_stmt)
        return [dict(row) for row in query_result.mappings().all()]

    async def get_by_game(self, web_player_id: str, game_id: str) -> dict[str, Any] | None:
        """Return an owned, non-archived web session by game id, or None."""
        lookup_stmt = (
            select(tbl.sessions)
            .join(tbl.game_states, tbl.game_states.c.session_id == tbl.sessions.c.id)
            .where(tbl.sessions.c.web_player_id == web_player_id)
            .where(tbl.sessions.c.archived_at.is_(None))
            .where(tbl.game_states.c.id == game_id)
            .limit(1)
        )
        query_result = await self._session.execute(lookup_stmt)
        row = query_result.mappings().first()
        return dict(row) if row else None

    async def archive(self, web_player_id: str, game_id: str) -> bool:
        """Soft-delete an owned web game, returning False for absent/foreign ids."""
        owned_session = await self.get_by_game(web_player_id, game_id)
        if owned_session is None:
            return False
        archive_stmt = (
            update(tbl.sessions)
            .where(tbl.sessions.c.id == owned_session["id"])
            .values(archived_at=func.clock_timestamp(), updated_at=func.clock_timestamp())
        )
        await self._session.execute(archive_stmt)
        return True
