"""Admin beta-operations routes: invites, feedback review/export, LLM cost summary, reliability."""

from __future__ import annotations

import csv
import re
from datetime import datetime
from io import StringIO
from typing import Any

from fastapi import Request, Response
from pydantic import BaseModel, StrictStr, ValidationError, field_validator

from costs.reports import build_cost_summary
from db.repo_admin_reliability import VALID_WINDOWS, reliability_aggregates
from db.repo_beta_invites import BetaInviteStore
from interfaces import admin_route_helpers as helpers

_HTTP_BAD_REQUEST = 400
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DEFAULT_FEEDBACK_LIMIT = 500
_DEFAULT_WINDOW = "24h"
_CSV_FIELDS = (
    "created_at",
    "user_id",
    "user_email",
    "game_id",
    "session_id",
    "turn_number",
    "category",
    "setting",
    "message",
)
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@")


class InviteRequest(BaseModel):
    """Body of ``POST /admin/beta/invites``: one normalised, well-formed email."""

    email: StrictStr

    @field_validator("email")
    @classmethod
    def _normalise(cls, raw_email: str) -> str:
        email = raw_email.strip().lower()
        if not _EMAIL_RE.fullmatch(email):
            raise ValueError("invalid email")
        return email


async def list_beta_invites(request: Request) -> dict[str, Any]:
    """Return beta invite rows for admin management."""
    async with helpers.open_session(request) as db_session:
        invites = await BetaInviteStore(db_session).list_invites()
    return {"invites": invites}


async def create_beta_invite(request: Request) -> Any:
    """Create or re-enable a beta invite from the admin dashboard."""
    try:
        payload = await request.json()
    except ValueError:
        payload = {}
    try:
        invite_request = InviteRequest.model_validate(payload)
    except ValidationError:
        return helpers.error_response("Valid email is required", _HTTP_BAD_REQUEST)
    async with helpers.open_session(request) as db_session:
        invite = await BetaInviteStore(db_session).upsert_invite(invite_request.email)
        await db_session.commit()
    return {"invite": invite}


async def _recent_feedback(request: Request) -> list[dict[str, Any]]:
    raw_limit = request.query_params.get("limit")
    limit = _DEFAULT_FEEDBACK_LIMIT if raw_limit is None else int(raw_limit)
    async with helpers.open_repo(request) as repo:
        return await repo.feedback.list_recent(limit=limit)


async def list_feedback(request: Request) -> dict[str, Any]:
    """Return recent beta feedback for admin review."""
    return {"feedback": await _recent_feedback(request)}


def _csv_cell(raw_value: Any) -> str:
    """Return a CSV-safe cell: spreadsheet formulas in user-controlled text are neutralised."""
    text = "" if raw_value is None else str(raw_value)
    return f"'{text}" if text.lstrip().startswith(_CSV_FORMULA_PREFIXES) else text


async def export_feedback_csv(request: Request) -> Response:
    """Export recent beta feedback as CSV for offline review."""
    rows = await _recent_feedback(request)
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=_CSV_FIELDS, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({field: _csv_cell(row.get(field)) for field in _CSV_FIELDS})
    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=storyteller-beta-feedback.csv"},
    )


def _optional_datetime(raw_datetime: str | None) -> datetime | None:
    """Parse an optional ISO datetime query param (a trailing ``Z`` means UTC)."""
    return datetime.fromisoformat(raw_datetime.replace("Z", "+00:00")) if raw_datetime else None


async def _cost_summary_payload(request: Request) -> dict[str, Any]:
    """Fetch usage rows for the requested period and return the cost summary."""
    query = request.query_params
    start_at = _optional_datetime(query.get("start_at"))
    end_at = _optional_datetime(query.get("end_at"))
    async with helpers.open_repo(request) as repo:
        rows = await repo.ai_logs.usage_summary(start_at=start_at, end_at=end_at)
    return build_cost_summary(rows, helpers.get_cfg(request))


async def beta_cost_summary(request: Request) -> Any:
    """Return prompt-free beta LLM usage and cost summary JSON."""
    try:
        payload = await _cost_summary_payload(request)
    except ValueError:
        return helpers.error_response("Invalid ISO datetime query parameter", _HTTP_BAD_REQUEST)
    return {**payload, "currency": "USD", "date_basis": "UTC"}


async def reliability_summary(request: Request) -> Any:
    """Return aggregated reliability counters grouped by (agent, event_type).

    Query param ``window``: one of ``24h``, ``7d``, ``30d`` (default ``24h``).
    Returns ``{window, rows: [{agent, event_type, total}]}``.
    """
    window = request.query_params.get("window", _DEFAULT_WINDOW)
    if window not in VALID_WINDOWS:
        return helpers.error_response(
            "window must be one of: {0}".format(", ".join(sorted(VALID_WINDOWS))),
            _HTTP_BAD_REQUEST,
        )
    async with helpers.open_repo(request) as repo:
        rows = await reliability_aggregates(repo.admin.session, window=window)
    return {"window": window, "rows": rows}
