"""Build a uvicorn ``Server`` for the player web UI."""

from __future__ import annotations

import uvicorn

_WEB_HOST = "0.0.0.0"  # noqa: S104  # bind all interfaces inside the container
_WEB_APP_TARGET = "interfaces.web.app:app"


def build_web_server(port: int) -> uvicorn.Server:
    """Return a configured ``uvicorn.Server``; ``log_config=None`` leaves logging to the caller's loguru sink."""
    config = uvicorn.Config(
        _WEB_APP_TARGET,
        host=_WEB_HOST,
        port=port,
        log_config=None,
        access_log=False,
    )
    return uvicorn.Server(config)
