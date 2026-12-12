"""Admin user-management and AI-usage aggregation query helpers."""

from __future__ import annotations

from typing import Any

from sqlalchemy import String, cast, desc, distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from db import repo_accounts, tables as tbl

_COL_ID = "id"
_BACKSLASH = "\\"
_LIKE_WILDCARDS = (_BACKSLASH, "%", "_")
_CALL_COUNT_KEY = "call_count"
_SESSION_COUNT_KEY = "session_count"
_PROMPT_TOKENS_KEY = "prompt_tokens"
_COMPLETION_TOKENS_KEY = "completion_tokens"
_TOTAL_TOKENS_KEY = "total_tokens"


def with_total_tokens(row: dict[str, Any]) -> dict[str, Any]:
    """Add ``total_tokens`` to a row containing prompt/completion token counts."""
    row[_TOTAL_TOKENS_KEY] = row[_PROMPT_TOKENS_KEY] + row[_COMPLETION_TOKENS_KEY]
    return row


def _usage_aggregates() -> tuple[Any, Any, Any]:
    """Return the ``call_count`` / ``prompt_tokens`` / ``completion_tokens`` aggregate columns."""
    logs = tbl.ai_call_logs
    return (
        func.count(logs.c.id).label(_CALL_COUNT_KEY),
        func.coalesce(func.sum(logs.c.prompt_tokens), 0).label(_PROMPT_TOKENS_KEY),
        func.coalesce(func.sum(logs.c.completion_tokens), 0).label(_COMPLETION_TOKENS_KEY),
    )


def _usage_subquery(key_col: Any, group_col: Any) -> Any:
    """Build an aggregate usage subquery selecting ``key_col`` grouped by ``group_col``."""
    return select(key_col, *_usage_aggregates()).group_by(group_col).subquery()


def _coalesced_usage(usage: Any) -> tuple[Any, Any, Any]:
    """Return the subquery's usage columns with NULLs (no logs) coalesced to 0."""
    return (
        func.coalesce(usage.c.call_count, 0).label(_CALL_COUNT_KEY),
        func.coalesce(usage.c.prompt_tokens, 0).label(_PROMPT_TOKENS_KEY),
        func.coalesce(usage.c.completion_tokens, 0).label(_COMPLETION_TOKENS_KEY),
    )


def _escape_like(term: str) -> str:
    """Escape LIKE wildcards so pasted UUIDs don't behave as patterns."""
    escaped = term
    for char in _LIKE_WILDCARDS:
        escaped = escaped.replace(char, "{0}{1}".format(_BACKSLASH, char))
    return escaped


def apply_search_filter(stmt: Select, search: str) -> Select:
    """Add an ILIKE substring filter over id / web_player_id."""
    pattern = "%{0}%".format(_escape_like(search))
    columns = (
        tbl.sessions.c.id,
        tbl.sessions.c.web_player_id,
    )
    predicates = [cast(col, String).ilike(pattern, escape=_BACKSLASH) for col in columns]
    return stmt.where(or_(*predicates))


async def list_users(session: AsyncSession, *, email_query: str | None = None) -> list[dict]:
    """List user accounts with session counts and aggregate AI usage."""
    logs = tbl.ai_call_logs
    usage = _usage_subquery(logs.c.user_id.label(_COL_ID), logs.c.user_id)
    stmt = (
        select(
            tbl.accounts.c.id,
            tbl.accounts.c.supabase_user_id,
            tbl.accounts.c.email,
            tbl.accounts.c.plan,
            tbl.accounts.c.is_admin,
            tbl.accounts.c.created_at,
            tbl.accounts.c.updated_at,
            func.count(distinct(tbl.sessions.c.id)).label(_SESSION_COUNT_KEY),
            *_coalesced_usage(usage),
        )
        .outerjoin(tbl.sessions, tbl.sessions.c.web_player_id == tbl.accounts.c.id)
        .outerjoin(usage, usage.c.id == cast(tbl.accounts.c.id, String))
        .group_by(tbl.accounts.c.id, usage.c.call_count, usage.c.prompt_tokens, usage.c.completion_tokens)
        .order_by(tbl.accounts.c.created_at.desc(), tbl.accounts.c.id.desc())
    )
    if email_query:
        pattern = "%{0}%".format(_escape_like(email_query))
        stmt = stmt.where(tbl.accounts.c.email.ilike(pattern, escape=_BACKSLASH))
    rows = await session.execute(stmt)
    return [with_total_tokens(dict(row)) for row in rows.mappings()]


async def get_user_detail(session: AsyncSession, account_id: str) -> dict | None:
    """Return one account with aggregate AI usage, sessions, invites, and feedback."""
    account_id_col = cast(tbl.accounts.c.id, String)
    account_rows = await session.execute(
        select(tbl.accounts).where(account_id_col == account_id),
    )
    account = account_rows.mappings().first()
    if account is None:
        return None
    account_email = account["email"]
    return {
        "account": dict(account),
        "usage": await _user_usage(session, account_id),
        "sessions": await _user_sessions(session, account_id),
        "invites": await _load_user_invites(session, account_email),
        "feedback": await _load_user_feedback(session, account_id),
    }


async def _user_usage(session: AsyncSession, account_id: str) -> dict[str, int]:
    """Return aggregate AI usage for one user."""
    usage_rows = await session.execute(
        select(*_usage_aggregates()).where(tbl.ai_call_logs.c.user_id == account_id),
    )
    row = usage_rows.mappings().first()
    if row is None:
        return {
            _CALL_COUNT_KEY: 0,
            _PROMPT_TOKENS_KEY: 0,
            _COMPLETION_TOKENS_KEY: 0,
            _TOTAL_TOKENS_KEY: 0,
        }
    return with_total_tokens(dict(row))


async def _user_sessions(session: AsyncSession, account_id: str) -> list[dict]:
    """Return session summaries and usage totals for one user."""
    logs = tbl.ai_call_logs
    usage = _usage_subquery(logs.c.session_id, logs.c.session_id)
    stmt = (
        select(
            tbl.sessions.c.id,
            tbl.sessions.c.web_player_id,
            tbl.sessions.c.state,
            tbl.sessions.c.language,
            tbl.sessions.c.title,
            tbl.sessions.c.created_at,
            tbl.sessions.c.updated_at,
            tbl.game_states.c.turn_count,
            tbl.game_states.c.game_clock,
            tbl.game_states.c.game_time,
            tbl.game_states.c.conversation_log,
            tbl.game_states.c.scene_conversation_log,
            tbl.game_states.c.scene_action_log,
            *_coalesced_usage(usage),
        )
        .outerjoin(tbl.game_states, tbl.game_states.c.session_id == tbl.sessions.c.id)
        .outerjoin(usage, usage.c.session_id == tbl.sessions.c.id)
        .where(cast(tbl.sessions.c.web_player_id, String) == account_id)
        .order_by(tbl.sessions.c.updated_at.desc(), tbl.sessions.c.id.desc())
    )
    rows = await session.execute(stmt)
    return [with_total_tokens(dict(row)) for row in rows.mappings()]


async def _load_user_invites(session: AsyncSession, email: str | None) -> list[dict]:
    """Return invites whose lowercased email matches this account's email."""
    if not email:
        return []
    normalized = repo_accounts.normalize_email(email)
    stmt = (
        select(tbl.beta_invites)
        .where(tbl.beta_invites.c.email == normalized)
        .order_by(desc(tbl.beta_invites.c.invited_at), desc(tbl.beta_invites.c.id))
    )
    rows = await session.execute(stmt)
    return [dict(row) for row in rows.mappings()]


async def _load_user_feedback(session: AsyncSession, account_id: str) -> list[dict]:
    """Return feedback rows submitted by this account, newest first."""
    user_id_col = cast(tbl.beta_feedback.c.user_id, String)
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
            tbl.settings.c.name.label("setting"),
        )
        .outerjoin(tbl.game_states, tbl.game_states.c.id == tbl.beta_feedback.c.game_id)
        .outerjoin(tbl.settings, tbl.settings.c.game_state_id == tbl.game_states.c.id)
        .where(user_id_col == account_id)
        .order_by(desc(tbl.beta_feedback.c.created_at), desc(tbl.beta_feedback.c.id))
    )
    rows = await session.execute(stmt)
    return [dict(row) for row in rows.mappings()]
