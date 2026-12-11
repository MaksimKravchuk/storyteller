"""Player-facing web errors: each carries its HTTP answer, one app-wide handler renders it.

Services raise these; no route translates them. ``create_app`` registers
:func:`handle_player_error` for :class:`PlayerFacingError` and for the safety
layer's :class:`SafetyRejectedError`, and the SSE stream reuses :func:`http_answer`
so a streamed ``error`` event carries the status/detail the plain route would return.
"""

from __future__ import annotations

from fastapi import Request, status
from fastapi.responses import JSONResponse

from safety.moderator import SafetyRejectedError

_START_UNAVAILABLE_DETAIL = "Storyteller is temporarily unable to start games. Please try again later."
_START_FAILED_DETAIL = "Storyteller could not start this game. Please try another premise or try again."
_NO_POSTER_DETAIL = "No poster for this story"


class PlayerFacingError(Exception):
    """Base for errors whose HTTP status and ``detail`` are safe to show the player."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    detail: str = "Something went wrong. Please try again."


class GameNotFoundError(PlayerFacingError):
    """Raised when a web player has no active game or unknown game_id."""

    status_code = status.HTTP_404_NOT_FOUND
    detail = "No active game"


class GameStartUnavailableError(PlayerFacingError):
    """Raised when provider/configuration problems make game start unavailable."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    detail = _START_UNAVAILABLE_DETAIL


class GameStartFailedError(PlayerFacingError):
    """Raised when runtime game-start failures should be reported safely to players."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    detail = _START_FAILED_DETAIL


class PosterError(PlayerFacingError):
    """Base class for poster refusals; the app answers ``status_code`` / ``detail``."""

    status_code = status.HTTP_404_NOT_FOUND
    detail = _NO_POSTER_DETAIL


class PosterUnavailableError(PosterError):
    """Illustrations are switched off or no image provider is configured."""


class PosterMissingError(PosterError):
    """The story has no playbill to illustrate."""


class PosterExistsError(PosterError):
    """The story already has its one illustration."""

    status_code = status.HTTP_409_CONFLICT
    detail = "This story already has its poster."


class PosterQuotaError(PosterError):
    """The player used up today's illustrations."""

    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    detail = "You have painted today's posters. Try again tomorrow."


class PosterFailedError(PosterError):
    """The image provider failed to produce an image."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    detail = "The painter could not finish this poster. Please try again later."


PLAYER_ERRORS = (PlayerFacingError, SafetyRejectedError)


def http_answer(exc: PlayerFacingError | SafetyRejectedError) -> tuple[int, str]:
    """Return the ``(status, detail)`` the player gets for ``exc``."""
    if isinstance(exc, SafetyRejectedError):
        return status.HTTP_400_BAD_REQUEST, exc.refusal_message
    return exc.status_code, exc.detail


async def handle_player_error(request: Request, exc: Exception) -> JSONResponse:
    """FastAPI exception handler: render a player-facing error as ``{"detail": ...}``."""
    if not isinstance(exc, PLAYER_ERRORS):
        raise exc
    status_code, detail = http_answer(exc)
    return JSONResponse({"detail": detail}, status_code=status_code)


def is_provider_auth_error(exc: Exception) -> bool:
    """Return True for common LLM provider credential/authentication failures."""
    exc_type_names = {type(exc).__name__}
    exc_type_names.update(base.__name__ for base in type(exc).__mro__)
    if any("AuthenticationError" in name or "PermissionDeniedError" in name for name in exc_type_names):
        return True

    message = str(exc).lower()
    return any(
        marker in message
        for marker in (
            "invalid_api_key",
            "invalid api key",
            "invalid x-api-key",
            "incorrect api key",
            "authentication",
            "unauthorized",
        )
    )
