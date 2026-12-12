"""FastAPI app factory for the Storyteller web UI.

Run in development with::

    uv run uvicorn interfaces.web.app:app --reload
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger

from interfaces.admin.router import router as admin_router
from interfaces.web import auth_routes, errors, routes, routes_library
from interfaces.web.deps import player_id_middleware
from safety.moderator import SafetyRejectedError

_STATIC_DIR = Path(__file__).parent / "static"
_GENERIC_PLAYER_ERROR = "Something went wrong. Please try again."
# Order matters: ``/api/games/current`` (routes) must match before ``/api/games/{game_id}`` (library).
_ROUTERS = (auth_routes.router, routes.router, routes_library.router, admin_router)


async def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Return a stable player-facing error while logging internals server-side."""
    logger.exception(
        "Unhandled web UI error while serving {} {}",
        request.method,
        request.url.path,
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": _GENERIC_PLAYER_ERROR},
    )


def create_app() -> FastAPI:
    """Create the FastAPI application instance."""
    fastapi_app = FastAPI(title="Storyteller Web", version="0.1.0")
    fastapi_app.add_exception_handler(Exception, _unhandled_exception_handler)
    fastapi_app.add_exception_handler(errors.PlayerFacingError, errors.handle_player_error)
    fastapi_app.add_exception_handler(SafetyRejectedError, errors.handle_player_error)
    fastapi_app.middleware("http")(player_id_middleware)
    for api_router in _ROUTERS:
        fastapi_app.include_router(api_router)
    fastapi_app.mount(
        "/static",
        StaticFiles(directory=_STATIC_DIR),
        name="static",
    )
    return fastapi_app


app = create_app()
