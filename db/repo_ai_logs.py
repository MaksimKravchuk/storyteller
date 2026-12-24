"""Telemetry stores for GameRepository: AI call logs and structured turn events.

Turn events are dice rolls, item responses, NPC actions, and reliability snapshots.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Date, String, cast, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from db import tables as tbl
from db._rows import fetch_rows


def usage_columns() -> list[ColumnElement[Any]]:
    """Return the ``call_count`` / ``prompt_tokens`` / ``completion_tokens`` aggregate columns."""
    logs = tbl.ai_call_logs.c
    return [
        func.count(logs.id).label("call_count"),
        func.coalesce(func.sum(logs.prompt_tokens), 0).label("prompt_tokens"),
        func.coalesce(func.sum(logs.completion_tokens), 0).label("completion_tokens"),
    ]


def _missing_usage_count() -> ColumnElement[int]:
    logs = tbl.ai_call_logs.c
    lacks_usage = logs.prompt_tokens.is_(None) | logs.completion_tokens.is_(None)
    return func.count().filter(lacks_usage).label("missing_usage_count")


def with_total_tokens(row: dict[str, Any]) -> dict[str, Any]:
    """Add ``total_tokens`` to a row containing prompt/completion token counts."""
    row["total_tokens"] = row["prompt_tokens"] + row["completion_tokens"]
    return row


class AILogStore:
    """Persists and retrieves AI call log entries."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save(
        self,
        logs: list[dict[str, Any]],
        turn_number: int | None = None,
        user_id: str | None = None,
        game_state_id: str | None = None,
    ) -> None:
        """Batch insert AI call log entries with optional beta attribution."""
        if not logs:
            return
        rows = [
            {
                "id": str(uuid.uuid4()),
                "session_id": entry["session_id"],
                "turn_number": turn_number,
                "user_id": user_id,
                "game_state_id": game_state_id,
                "agent_name": entry["agent_name"],
                "model": entry["model"],
                "system_prompt": entry["system_prompt"],
                "messages": entry["messages"],
                "response_content": entry["response_content"],
                "prompt_tokens": entry.get("prompt_tokens"),
                "completion_tokens": entry.get("completion_tokens"),
                "duration_ms": entry.get("duration_ms"),
                "call_sequence": entry.get("call_sequence"),
                "parent_agent": entry.get("parent_agent"),
            }
            for entry in logs
        ]
        await self._session.execute(tbl.ai_call_logs.insert(), rows)

    async def get(self, session_id: str, turn_number: int | None = None, limit: int = 200) -> list[dict[str, Any]]:
        """Get AI call logs for a session, optionally filtered by turn."""
        logs = tbl.ai_call_logs
        stmt = select(logs).where(logs.c.session_id == session_id).order_by(logs.c.created_at).limit(limit)
        if turn_number is not None:
            stmt = stmt.where(logs.c.turn_number == turn_number)
        return await fetch_rows(self._session, stmt)

    async def usage_summary(
        self, *, start_at: datetime | None = None, end_at: datetime | None = None
    ) -> list[dict[str, Any]]:
        """Aggregate token usage by user, session, game, UTC day, and model."""
        logs = tbl.ai_call_logs.c
        utc_day = cast(logs.created_at, Date).label("utc_day")
        group = (logs.user_id, logs.session_id, logs.game_state_id, logs.model, utc_day)
        stmt = (
            select(
                *group,
                *usage_columns(),
                func.min(logs.created_at).label("started_at"),
                func.max(logs.created_at).label("ended_at"),
                _missing_usage_count(),
            )
            .group_by(*group)
            .order_by(utc_day, logs.user_id, logs.model)
        )
        if start_at is not None:
            stmt = stmt.where(logs.created_at >= start_at)
        if end_at is not None:
            stmt = stmt.where(logs.created_at < end_at)
        return [with_total_tokens(row) for row in await fetch_rows(self._session, stmt)]

    async def usage_by_model(self) -> list[dict[str, Any]]:
        """Aggregate all-time token usage by model only (enough for budget checks, one row per model)."""
        model = tbl.ai_call_logs.c.model
        stmt = select(model, *usage_columns(), _missing_usage_count()).group_by(model)
        return await fetch_rows(self._session, stmt)

    async def turn_count_for_user(self, user_id: str, *, start_at: datetime, end_at: datetime) -> int:
        """Count successful persisted turns for a web user in a time window."""
        logs = tbl.ai_call_logs.c
        # Turn numbers repeat across sessions, so a turn is identified by both.
        turn_key = func.concat(logs.session_id, ":", cast(logs.turn_number, String))
        stmt = select(func.count(distinct(turn_key))).where(
            logs.user_id == user_id,
            logs.turn_number.is_not(None),
            logs.created_at >= start_at,
            logs.created_at < end_at,
        )
        return (await self._session.execute(stmt)).scalar_one()


class TurnEventStore:
    """Persists and retrieves structured per-turn events."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save(
        self,
        events: list[dict[str, Any]],
        *,
        session_id: str,
        turn_number: int | None,
        scene_number: int | None = None,
    ) -> None:
        """Batch insert turn event rows. No-op when ``events`` is empty."""
        if not events:
            return
        rows = [
            {
                "id": str(uuid.uuid4()),
                "session_id": session_id,
                "turn_number": turn_number,
                "scene_number": scene_number,
                "event_type": entry["event_type"],
                "agent_name": entry.get("agent_name"),
                "npc_id": entry.get("npc_id"),
                "payload": entry["payload"],
                "sequence": entry.get("sequence"),
            }
            for entry in events
        ]
        await self._session.execute(tbl.turn_events.insert(), rows)

    async def get(
        self,
        session_id: str,
        *,
        turn_number: int | None = None,
        npc_id: str | None = None,
        event_type: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """Get turn events for a session, optionally filtered by turn/npc/type."""
        events = tbl.turn_events
        filters = {"turn_number": turn_number, "npc_id": npc_id, "event_type": event_type}
        stmt = (
            select(events)
            .where(events.c.session_id == session_id)
            .where(*(events.c[name] == wanted for name, wanted in filters.items() if wanted is not None))
            .order_by(events.c.created_at, events.c.sequence)
            .limit(limit)
        )
        return await fetch_rows(self._session, stmt)
