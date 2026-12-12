"""Admin dashboard — FastAPI router mounted at ``/admin`` for inspecting game sessions."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Request
from starlette.responses import HTMLResponse, Response

from interfaces.admin import routes as admin_routes
from interfaces.admin import routes_beta as admin_routes_beta
from interfaces.admin import routes_settings as admin_routes_settings
from interfaces.admin.auth import require_admin

_GET = "GET"
_DASHBOARD_HTML = Path(__file__).parent / "dashboard.html"
_HTTP_NOT_FOUND = 404
_ROUTES = (
    (_GET, "/sessions", admin_routes.list_sessions),
    (_GET, "/sessions/{id}", admin_routes.session_detail),
    (_GET, "/sessions/{id}/conversation", admin_routes.conversation),
    (_GET, "/sessions/{id}/knowledge", admin_routes.knowledge),
    (_GET, "/sessions/{id}/events", admin_routes.events),
    (_GET, "/sessions/{id}/npcs", admin_routes.npcs),
    (_GET, "/sessions/{id}/npcs/{npc_id}", admin_routes.npc_detail),
    (_GET, "/sessions/{id}/locations", admin_routes.locations),
    (_GET, "/sessions/{id}/scenes", admin_routes.scenes),
    (_GET, "/sessions/{id}/ai-calls", admin_routes.ai_calls),
    (_GET, "/sessions/{id}/turn-events", admin_routes.turn_events),
    (_GET, "/sessions/{id}/models", admin_routes.session_models),
    (_GET, "/admin/users", admin_routes.list_users),
    (_GET, "/admin/users/{id}", admin_routes.user_detail),
    (_GET, "/admin/beta/cost-summary", admin_routes_beta.beta_cost_summary),
    (_GET, "/admin/beta/feedback", admin_routes_beta.list_feedback),
    (_GET, "/admin/beta/feedback.csv", admin_routes_beta.export_feedback_csv),
    (_GET, "/admin/beta/invites", admin_routes_beta.list_beta_invites),
    ("POST", "/admin/beta/invites", admin_routes_beta.create_beta_invite),
    (_GET, "/admin/reliability", admin_routes_beta.reliability_summary),
    (_GET, "/settings/keys", admin_routes_settings.get_keys),
    (_GET, "/settings/models", admin_routes_settings.get_models),
    ("POST", "/settings/models", admin_routes_settings.set_model),
    (_GET, "/settings/search", admin_routes_settings.get_search),
    ("POST", "/settings/search", admin_routes_settings.set_search),
    ("DELETE", "/settings/search", admin_routes_settings.clear_search),
)


async def dashboard(request: Request) -> Response:
    """Serve the dashboard HTML page."""
    if _DASHBOARD_HTML.exists():
        return HTMLResponse(_DASHBOARD_HTML.read_text())
    return Response("Dashboard HTML not found", status_code=_HTTP_NOT_FOUND)


def _build_router() -> APIRouter:
    """Dashboard page (open) plus the admin-gated ``/api`` routes, all under ``/admin``."""
    admin_router = APIRouter(prefix="/admin", include_in_schema=False)
    api = APIRouter(prefix="/api", dependencies=[Depends(require_admin)])
    for path in ("", "/"):
        admin_router.add_api_route(path, dashboard, methods=[_GET])
    for method, path, endpoint in _ROUTES:
        api.add_api_route(path, endpoint, methods=[method], response_model=None)
    admin_router.include_router(api)
    return admin_router


router = _build_router()
