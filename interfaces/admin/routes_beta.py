"""Admin beta-operations routes: login links, feedback review/export, LLM cost summary, reliability."""

from __future__ import annotations

import csv
import re
from datetime import datetime
from io import StringIO
from typing import Any

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictStr, field_validator

from costs.reports import build_cost_summary
from db.repo_admin import VALID_WINDOWS, reliability_aggregates
from interfaces.admin import route_helpers as helpers
from interfaces.web.auth import set_login_cookie

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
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


class NewPlayerRequest(BaseModel):
    """Body of ``POST /admin/users``: one normalised, well-formed email."""

    email: StrictStr

    @field_validator("email")
    @classmethod
    def _normalise(cls, raw_email: str) -> str:
        email = raw_email.strip().lower()
        if not _EMAIL_RE.fullmatch(email):
            raise ValueError("invalid email")
        return email


def _new_link_response(request: Request, account_id: str, login_key: str) -> Response:
    """Return the new key; an admin who replaced their own link stays signed in here, or they would never see it."""
    response = JSONResponse({"login_key": login_key})
    if getattr(request.state, "admin_account_id", None) == account_id:
        set_login_cookie(response, login_key)
    return response


async def create_user(request: Request) -> Any:
    """Create the player's account if needed and return its new login key, shown only this once."""
    body = await helpers.parse_body(request, NewPlayerRequest, lambda _field: "Valid email is required")
    if isinstance(body, Response):
        return body
    async with helpers.open_repo(request) as repo:
        account_id = await repo.accounts.get_or_create(body.email)
        login_key = await repo.accounts.issue_login_key(account_id)
    assert login_key is not None  # the account exists: get_or_create just returned it
    return _new_link_response(request, account_id, login_key)


async def issue_login_link(request: Request) -> Any:
    """Replace the account's login key; the previous link and its signed-in browsers stop working."""
    account_id = request.path_params["id"]
    async with helpers.open_repo(request) as repo:
        login_key = await repo.accounts.issue_login_key(account_id)
    if login_key is None:
        return helpers.error_response("user not found", 404)
    return _new_link_response(request, account_id, login_key)


async def revoke_login_link(request: Request) -> Any:
    """Turn the account's login link off."""
    async with helpers.open_repo(request) as repo:
        revoked = await repo.accounts.revoke_login_key(request.path_params["id"])
    return {"revoked": True} if revoked else helpers.error_response("user not found", 404)


async def _recent_feedback(request: Request) -> list[dict[str, Any]]:
    limit = int(request.query_params.get("limit", "500"))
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


async def beta_cost_summary(request: Request) -> Any:
    """Return prompt-free beta LLM usage and cost summary JSON for the requested period."""
    query = request.query_params
    try:
        start_at = _optional_datetime(query.get("start_at"))
        end_at = _optional_datetime(query.get("end_at"))
        async with helpers.open_repo(request) as repo:
            rows = await repo.ai_logs.usage_summary(start_at=start_at, end_at=end_at)
        payload = build_cost_summary(rows, helpers.get_cfg(request))
    except ValueError:
        return helpers.error_response("Invalid ISO datetime query parameter", 400)
    return {**payload, "currency": "USD", "date_basis": "UTC"}


async def reliability_summary(request: Request) -> Any:
    """Return reliability counters grouped by (agent, event_type) over ``window`` (24h / 7d / 30d)."""
    window = request.query_params.get("window", "24h")
    if window not in VALID_WINDOWS:
        return helpers.error_response(f"window must be one of: {', '.join(sorted(VALID_WINDOWS))}", 400)
    async with helpers.open_repo(request) as repo:
        rows = await reliability_aggregates(repo.admin.session, window=window)
    return {"window": window, "rows": rows}
