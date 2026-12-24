"""Reads shared by the stores: run a SELECT and return plain dicts."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Executable, Table, select
from sqlalchemy.ext.asyncio import AsyncSession


async def fetch_rows(session: AsyncSession, stmt: Executable) -> list[dict[str, Any]]:
    result = await session.execute(stmt)
    return [dict(row) for row in result.mappings()]


async def fetch_first(session: AsyncSession, stmt: Executable) -> dict[str, Any] | None:
    row = (await session.execute(stmt)).mappings().first()
    return None if row is None else dict(row)


async def rows_for_game_state(
    session: AsyncSession, table: Table, game_state_id: str, *criteria: Any
) -> list[dict[str, Any]]:
    return await fetch_rows(session, select(table).where(table.c.game_state_id == game_state_id, *criteria))


async def first_for_game_state(
    session: AsyncSession, table: Table, game_state_id: str, *criteria: Any
) -> dict[str, Any] | None:
    return await fetch_first(session, select(table).where(table.c.game_state_id == game_state_id, *criteria))
