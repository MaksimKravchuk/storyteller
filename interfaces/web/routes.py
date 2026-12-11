"""HTTP routes for the player web UI: app shell, game start/turns, SSE turn stream, beta feedback.

Route handlers are intentionally thin: parse input and call the service layer. Service errors
are ``PlayerFacingError`` subclasses that carry their own HTTP answer; the app-wide handler
registered in ``app.create_app`` renders them, so no handler maps exceptions.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from config import Config, get_api_key_for_provider, resolve_model_config
from db.repository import GameRepository
from defaults.player_character import TEMPLATE_CHARACTER
from interfaces.web import action_stream, deps, schemas, service
from interfaces.web.auth import PlayerFeedbackContext

router = APIRouter()

_STATIC_DIR = Path(__file__).parent / "static"
_INDEX_HTML = _STATIC_DIR / "index.html"
_READINESS_MISSING_CREDENTIALS = "Storyteller is not ready to start games: missing LLM provider credentials."

PlayerCtxDep = Annotated[PlayerFeedbackContext, Depends(deps.get_beta_player_context)]
CfgDep = Annotated[Config, Depends(deps.get_cfg)]
RepoDep = Annotated[GameRepository, Depends(deps.get_repo)]


def required_llm_providers(cfg: Config) -> list[str]:
    """Return the distinct LLM providers required to start and narrate a game."""
    model_ids = [cfg.director_model, cfg.agent_model, cfg.narrator_model]
    if cfg.dramaturge_enabled:
        model_ids.append(cfg.dramaturge_model)
    return sorted({resolve_model_config(model_id).provider for model_id in model_ids})


@router.get("/manifest.webmanifest", include_in_schema=False)
async def manifest() -> FileResponse:
    """Serve the PWA manifest from the top level for installability."""
    return FileResponse(_STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")


@router.get("/sw.js", include_in_schema=False)
async def service_worker() -> FileResponse:
    """Serve the service worker from the top level so it can control the app shell."""
    return FileResponse(_STATIC_DIR / "sw.js", media_type="text/javascript")


@router.get("/", include_in_schema=False)
async def index() -> FileResponse:
    """Serve the single-page HTML shell."""
    return FileResponse(_INDEX_HTML)


@router.get("/healthz", include_in_schema=False)
async def healthz() -> dict[str, str]:
    """Liveness probe — does not touch the database or any agent."""
    return {"status": "ok"}


@router.get("/readyz", include_in_schema=False, response_model=None)
async def readyz(cfg: CfgDep) -> object:
    """Readiness probe for player-startable demo dependencies."""
    required_providers = required_llm_providers(cfg)
    missing_providers = [provider for provider in required_providers if not get_api_key_for_provider(provider, cfg)]
    if missing_providers:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "unavailable",
                "required_providers": required_providers,
                "missing_providers": missing_providers,
                "detail": _READINESS_MISSING_CREDENTIALS,
            },
        )
    return {"status": "ok", "required_providers": required_providers, "missing_providers": []}


@router.get("/api/games/current", response_model=schemas.GameSnapshot)
async def get_current_game(
    player: PlayerCtxDep,
    cfg: CfgDep,
    repo: RepoDep,
) -> schemas.GameSnapshot:
    """Return the caller's current game, or 404 if none exists."""
    snapshot = await service.get_current_snapshot(repo, cfg, player.player_id)
    if snapshot is None:
        raise service.GameNotFoundError(player.player_id)
    return snapshot


@router.post(
    "/api/games",
    response_model=schemas.GameSnapshot,
    status_code=status.HTTP_201_CREATED,
)
async def start_game(
    body: schemas.StartGameRequest,
    player: PlayerCtxDep,
    cfg: CfgDep,
    repo: RepoDep,
) -> schemas.GameSnapshot:
    """Start a new game for the caller (replaces any existing one)."""
    start_request = service.StartGameParams(
        player_id=player.player_id,
        setting=body.setting,
        language=body.language,
        plan=player.plan,
        character=body.character,
        mature_content=player.mature_content,
    )
    return await service.start_game_for_player(repo, cfg, start_request)


@router.get(
    "/api/character-template",
    response_model=schemas.CharacterCreationInput,
    dependencies=[Depends(deps.get_beta_player_context)],
)
async def get_character_template() -> schemas.CharacterCreationInput:
    """Return the canned template character for one-click anonymous start.

    The UI offers a "Use template" button that fetches this and
    pre-populates the onboarding form, so a player who doesn't want to
    enter real personal info can start a game with a plausible default.
    """
    return schemas.CharacterCreationInput(
        name=TEMPLATE_CHARACTER.name,
        appearance=TEMPLATE_CHARACTER.appearance,
        inventory=list(TEMPLATE_CHARACTER.inventory),
    )


@router.post("/api/games/{game_id}/actions", response_model=schemas.ActionResponse)
async def post_action(
    game_id: str,
    body: schemas.ActionRequest,
    player: PlayerCtxDep,
    cfg: CfgDep,
    repo: RepoDep,
) -> schemas.ActionResponse:
    """Submit a player action against an existing game."""
    return await service.process_turn_for_player(repo, cfg, player, game_id, body)


@router.post("/api/games/{game_id}/actions/stream", response_class=StreamingResponse)
async def post_action_stream(
    game_id: str,
    body: schemas.ActionRequest,
    player: PlayerCtxDep,
    cfg: CfgDep,
    repo: RepoDep,
) -> StreamingResponse:
    """Submit a player action and stream its progress as server-sent events.

    Emits ``stage`` and ``delta`` (Narrator prose) events, then one ``done``
    carrying the same ``ActionResponse`` as ``POST .../actions``, or one
    ``error`` carrying the status and detail that route would have returned.
    """
    return action_stream.TurnStreamResponse(
        lambda: service.process_turn_for_player(repo, cfg, player, game_id, body),
    )


@router.post(
    "/api/games/{game_id}/feedback",
    response_model=schemas.FeedbackResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def post_feedback(
    game_id: str,
    body: schemas.FeedbackRequest,
    player: PlayerCtxDep,
    cfg: CfgDep,
    repo: RepoDep,
) -> schemas.FeedbackResponse:
    """Submit in-app beta feedback tied to the caller's owned game."""
    feedback_id = await service.submit_beta_feedback(
        repo,
        cfg,
        service.FeedbackSubmission(
            player_id=player.player_id,
            email=player.email,
            game_id=game_id,
            category=body.category,
            message=body.message,
        ),
    )
    return schemas.FeedbackResponse(feedback_id=feedback_id)
