"""Admin user-management and AI-usage aggregation query helpers."""

from __future__ import annotations

from typing import Any

from sqlalchemy import ColumnElement, Select, String, Subquery, cast, distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from db import tables as tbl
from db._rows import fetch_first, fetch_rows
from db.repo_accounts import normalize_email
from db.repo_ai_logs import usage_columns, with_total_tokens

# Session summary columns shared by the admin session list and the user detail page.
SESSION_SUMMARY_COLUMNS = (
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
)


def _coalesced_usage(usage: Subquery) -> list[ColumnElement[Any]]:
    """Return the subquery's usage columns with NULLs (no logs) coalesced to 0."""
    return [
        func.coalesce(usage.c[name], 0).label(name) for name in ("call_count", "prompt_tokens", "completion_tokens")
    ]


def _contains(column: ColumnElement[Any], term: str) -> ColumnElement[bool]:
    """ILIKE substring match, with wildcards escaped so pasted UUIDs don't behave as patterns."""
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return column.ilike(f"%{escaped}%", escape="\\")


def apply_search_filter(stmt: Select[Any], search: str) -> Select[Any]:
    """Add an ILIKE substring filter over id / web_player_id."""
    columns = (tbl.sessions.c.id, tbl.sessions.c.web_player_id)
    return stmt.where(or_(*(_contains(cast(column, String), search) for column in columns)))


async def list_users(session: AsyncSession, *, email_query: str | None = None) -> list[dict[str, Any]]:
    """List user accounts with session counts and aggregate AI usage."""
    accounts = tbl.accounts.c
    user_id = tbl.ai_call_logs.c.user_id
    usage = select(user_id.label("id"), *usage_columns()).group_by(user_id).subquery()
    stmt = (
        select(
            accounts.id,
            accounts.supabase_user_id,
            accounts.email,
            accounts.plan,
            accounts.is_admin,
            accounts.created_at,
            accounts.updated_at,
            func.count(distinct(tbl.sessions.c.id)).label("session_count"),
            *_coalesced_usage(usage),
        )
        .outerjoin(tbl.sessions, tbl.sessions.c.web_player_id == accounts.id)
        .outerjoin(usage, usage.c.id == cast(accounts.id, String))
        .group_by(accounts.id, usage.c.call_count, usage.c.prompt_tokens, usage.c.completion_tokens)
        .order_by(accounts.created_at.desc(), accounts.id.desc())
    )
    if email_query:
        stmt = stmt.where(_contains(accounts.email, email_query))
    return [with_total_tokens(row) for row in await fetch_rows(session, stmt)]


async def get_user_detail(session: AsyncSession, account_id: str) -> dict[str, Any] | None:
    """Return one account with aggregate AI usage, sessions, invites, and feedback."""
    account = await fetch_first(session, select(tbl.accounts).where(cast(tbl.accounts.c.id, String) == account_id))
    if account is None:
        return None
    usage = await session.execute(select(*usage_columns()).where(tbl.ai_call_logs.c.user_id == account_id))
    return {
        "account": account,
        "usage": with_total_tokens(dict(usage.mappings().one())),
        "sessions": await _user_sessions(session, account_id),
        "invites": await _user_invites(session, account["email"]),
        "feedback": await _user_feedback(session, account_id),
    }


async def _user_sessions(session: AsyncSession, account_id: str) -> list[dict[str, Any]]:
    """Return session summaries and usage totals for one user."""
    session_id = tbl.ai_call_logs.c.session_id
    usage = select(session_id, *usage_columns()).group_by(session_id).subquery()
    stmt = (
        select(
            *SESSION_SUMMARY_COLUMNS,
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
    return [with_total_tokens(row) for row in await fetch_rows(session, stmt)]


async def _user_invites(session: AsyncSession, email: str) -> list[dict[str, Any]]:
    """Return invites whose lowercased email matches this account's email."""
    invites = tbl.beta_invites
    stmt = select(invites).where(invites.c.email == normalize_email(email))
    return await fetch_rows(session, stmt.order_by(invites.c.invited_at.desc(), invites.c.id.desc()))


async def _user_feedback(session: AsyncSession, account_id: str) -> list[dict[str, Any]]:
    """Return feedback rows submitted by this account, newest first."""
    feedback = tbl.beta_feedback
    stmt = (
        select(feedback, tbl.settings.c.name.label("setting"))
        .outerjoin(tbl.game_states, tbl.game_states.c.id == feedback.c.game_id)
        .outerjoin(tbl.settings, tbl.settings.c.game_state_id == tbl.game_states.c.id)
        .where(cast(feedback.c.user_id, String) == account_id)
        .order_by(feedback.c.created_at.desc(), feedback.c.id.desc())
    )
    return await fetch_rows(session, stmt)
