"""Admin dashboard — FastAPI router mounted at ``/admin`` for inspecting game sessions."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Request
from starlette.responses import HTMLResponse, Response

from interfaces.admin import routes, routes_beta, routes_settings
from interfaces.admin.auth import require_admin

_DASHBOARD_HTML = Path(__file__).parent / "dashboard.html"
_ROUTES = (
    ("GET", "/sessions", routes.list_sessions),
    ("GET", "/sessions/{id}", routes.session_detail),
    ("GET", "/sessions/{id}/conversation", routes.conversation),
    ("GET", "/sessions/{id}/knowledge", routes.knowledge),
    ("GET", "/sessions/{id}/events", routes.events),
    ("GET", "/sessions/{id}/npcs", routes.npcs),
    ("GET", "/sessions/{id}/npcs/{npc_id}", routes.npc_detail),
    ("GET", "/sessions/{id}/locations", routes.locations),
    ("GET", "/sessions/{id}/scenes", routes.scenes),
    ("GET", "/sessions/{id}/ai-calls", routes.ai_calls),
    ("GET", "/sessions/{id}/turn-events", routes.turn_events),
    ("GET", "/sessions/{id}/models", routes.session_models),
    ("GET", "/admin/users", routes.list_users),
    ("POST", "/admin/users", routes_beta.create_user),
    ("GET", "/admin/users/{id}", routes.user_detail),
    ("POST", "/admin/users/{id}/login-link", routes_beta.issue_login_link),
    ("DELETE", "/admin/users/{id}/login-link", routes_beta.revoke_login_link),
    ("GET", "/admin/beta/cost-summary", routes_beta.beta_cost_summary),
    ("GET", "/admin/beta/feedback", routes_beta.list_feedback),
    ("GET", "/admin/beta/feedback.csv", routes_beta.export_feedback_csv),
    ("GET", "/admin/reliability", routes_beta.reliability_summary),
    ("GET", "/settings/keys", routes_settings.get_keys),
    ("GET", "/settings/models", routes_settings.get_models),
    ("POST", "/settings/models", routes_settings.set_model),
    ("GET", "/settings/search", routes_settings.get_search),
    ("POST", "/settings/search", routes_settings.set_search),
    ("DELETE", "/settings/search", routes_settings.clear_search),
)


async def dashboard(request: Request) -> Response:
    """Serve the dashboard HTML page."""
    if _DASHBOARD_HTML.exists():
        return HTMLResponse(_DASHBOARD_HTML.read_text())
    return Response("Dashboard HTML not found", status_code=404)


def _build_router() -> APIRouter:
    """Dashboard page (open) plus the admin-gated ``/api`` routes, all under ``/admin``."""
    admin_router = APIRouter(prefix="/admin", include_in_schema=False)
    api = APIRouter(prefix="/api", dependencies=[Depends(require_admin)])
    for path in ("", "/"):
        admin_router.add_api_route(path, dashboard, methods=["GET"])
    for method, path, endpoint in _ROUTES:
        api.add_api_route(path, endpoint, methods=[method], response_model=None)
    admin_router.include_router(api)
    return admin_router


router = _build_router()
