"""Business logic for the web interface: game lifecycle, turns, and beta feedback.

Thin layer between FastAPI routes and the underlying engine/repository.
Keeps route handlers free of engine wiring so they can be trivially tested
via ``app.dependency_overrides``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from loguru import logger

from config import Config
from db.repository import GameRepository
from engine.game_engine import GameEngine
from engine.session_ops import begin_session, restore_engine_with_admin_settings, resume_session
from interfaces.web import beta_policy, player_gestures, playbill, runtime, schemas, transcript, views
from interfaces.web.errors import (
    GameNotFoundError,
    GameStartFailedError,
    GameStartUnavailableError,
    is_provider_auth_error,
)
from models.player_character_input import PlayerCharacterInput

_STATE_PLAYING = "playing"
_DEFAULT_LANGUAGE = "English"
BetaAccessDeniedError = beta_policy.BetaAccessDeniedError


@dataclass(frozen=True)
class StartGameParams:
    """Bundle of parameters for ``service.start_game_for_player``."""

    player_id: str
    setting: str
    language: str
    plan: str = beta_policy.DEFAULT_USER_PLAN
    character: schemas.CharacterCreationInput | None = None
    mature_content: bool = False


@dataclass(frozen=True)
class FeedbackSubmission:
    """Bundle of fields needed to persist one beta feedback item."""

    player_id: str
    email: str | None
    game_id: str
    category: str
    message: str


def player_cfg(cfg: Config, mature_content: bool) -> Config:
    """Return ``cfg`` with the player's 18+ opt-in applied to content moderation."""
    return cfg.model_copy(update={"safety_mature_content": True}) if mature_content else cfg


def snapshot_from_engine(engine: GameEngine, language: str = _DEFAULT_LANGUAGE) -> schemas.GameSnapshot:
    """Build a ``schemas.GameSnapshot`` view from a fully-initialised engine.

    ``language`` is forwarded to ``build_transcript`` so history lines can
    be re-wrapped with language-appropriate entity lemmatisation.
    """
    game_state, _, _ = engine.assert_running()
    return schemas.GameSnapshot(
        game_id=str(game_state.uuid),
        setting=game_state.setting.name,
        transcript=transcript.build_transcript(game_state.conversation_log, language),
        turn_count=transcript.player_visible_turn_count(game_state.conversation_log),
        character=views.build_character_info(game_state),
        world=views.build_world_view(game_state),
    )


def session_language(session_row: Mapping[str, object]) -> str:
    """Extract a language from a session row, defaulting to English."""
    return str(session_row.get("language") or _DEFAULT_LANGUAGE)


async def owned_session_context(repo: GameRepository, player_id: str, game_id: str) -> tuple[str, str]:
    """Return the owned session id and language or raise a 404-safe error."""
    session_row = await repo.web_games.get_by_game(player_id, game_id)
    if session_row is None:
        raise GameNotFoundError(player_id)
    return str(session_row["id"]), session_language(session_row)


async def restore_engine(
    repo: GameRepository,
    cfg: Config,
    session_row: dict,
) -> GameEngine | None:
    """Load saved state for a session and return a restored engine, or None."""
    loaded = await repo.load_game_state(session_row["id"])
    if loaded is None:
        return None
    return await restore_engine_with_admin_settings(repo, cfg, loaded, session_language(session_row))


def _to_engine_character(character: schemas.CharacterCreationInput | None) -> PlayerCharacterInput | None:
    """Convert wire-side character to engine-layer; return None for blank payloads."""
    if character is None:
        return None
    if not character.name and not character.appearance and not character.inventory:
        return None
    return PlayerCharacterInput(
        name=character.name,
        appearance=character.appearance,
        inventory=list(character.inventory),
    )


async def snapshot_for_session(
    repo: GameRepository,
    cfg: Config,
    session_row: dict,
) -> schemas.GameSnapshot | None:
    """Restore the engine for a session row and snapshot it, or ``None`` when no saved state exists."""
    engine = await restore_engine(repo, cfg, session_row)
    if engine is None:
        return None
    return snapshot_from_engine(engine, session_language(session_row))


async def get_current_snapshot(
    repo: GameRepository,
    cfg: Config,
    player_id: str,
) -> schemas.GameSnapshot | None:
    """Return the current game snapshot for a web player, or ``None`` if none exists."""
    session_row = await repo.sessions.get_latest_web(player_id)
    if session_row is None:
        return None
    return await snapshot_for_session(repo, cfg, session_row)


async def _mark_session_playing(repo: GameRepository, session_id: str, language: str) -> None:
    """Mark the new web session playable before returning to the client."""
    await repo.sessions.update(session_id, state=_STATE_PLAYING, language=language)
    await repo.commit()


async def _prepare_started_engine(
    repo: GameRepository,
    cfg: Config,
    start_request: StartGameParams,
):
    """Run beta checks, create a session, and return its engine."""
    policy = beta_policy.BetaPolicy(repo, cfg)
    await policy.ensure_open()
    await policy.ensure_active_game_quota(start_request.player_id, start_request.plan)
    session_row = await repo.sessions.create_web(start_request.player_id)
    session_id = session_row["id"]
    engine = await begin_session(
        repo, player_cfg(cfg, start_request.mature_content), session_id, start_request.language
    )
    # Committed before any paid LLM call so a failed start can still log its spend against this session.
    await repo.commit()
    return session_id, engine


async def start_game_for_player(
    repo: GameRepository,
    cfg: Config,
    start_request: StartGameParams,
) -> schemas.GameSnapshot:
    """Create a fresh session for this web player and return the opening snapshot."""
    async with beta_policy.player_lock(start_request.player_id):
        session_id, engine = await _prepare_started_engine(repo, cfg, start_request)
        try:
            await runtime.StartPersistence(
                repo=repo,
                session_id=session_id,
                user_id=start_request.player_id,
                engine=engine,
                setting=start_request.setting,
                character=_to_engine_character(start_request.character),
            ).run()
        except Exception as exc:
            logger.exception("Failed to start web game for player {}", start_request.player_id)
            if is_provider_auth_error(exc):
                raise GameStartUnavailableError("LLM provider credentials rejected game start") from exc
            raise GameStartFailedError("Game start failed at runtime") from exc
        await playbill.save_playbill(repo, session_id, engine.assert_running()[0])
        await _mark_session_playing(repo, session_id, start_request.language)
        return snapshot_from_engine(engine, start_request.language)


async def process_turn_for_player(
    repo: GameRepository,
    cfg: Config,
    player_id: Any,
    game_id: str,
    request: schemas.ActionRequest,
) -> schemas.ActionResponse:
    """Process a player turn on an existing game.

    ``request`` carries exactly one of a free-text ``action`` or a
    structured ``gesture`` (enforced by :class:`schemas.ActionRequest`); a gesture
    is resolved against current state and composed into the session-language
    phrase before running the unchanged turn pipeline.

    Raises ``GameNotFoundError`` if the player has no game or the supplied
    ``game_id`` doesn't match — both yield 404 to avoid leaking existence.
    """
    player_identifier = player_id if isinstance(player_id, str) else str(player_id.player_id)
    async with beta_policy.player_lock(player_identifier):
        await beta_policy.BetaPolicy(repo, cfg).ensure_open()
        await beta_policy.BetaPolicy(repo, cfg).ensure_turn_quota(
            player_identifier,
            beta_policy.DEFAULT_USER_PLAN if isinstance(player_id, str) else str(player_id.plan),
        )
        session_id, language = await owned_session_context(repo, player_identifier, game_id)
        engine = await resume_session(
            repo,
            player_cfg(cfg, getattr(player_id, "mature_content", False)),
            session_id,
            language,
        )
        if engine is None:
            raise GameNotFoundError(player_identifier)

        if request.gesture is None:
            # schemas.ActionRequest guarantees a non-blank action whenever no gesture is set.
            phrase = request.action or ""
        else:
            phrase = player_gestures.compose_player_gesture(engine.assert_running()[0], language, request.gesture)

        return await runtime.ActionPersistence(
            repo=repo,
            session_id=session_id,
            engine=engine,
            action=phrase,
            language=language,
            user_id=player_identifier,
        ).run()


async def submit_beta_feedback(repo: GameRepository, cfg: Config, submission: FeedbackSubmission) -> str:
    """Store feedback for a game only after proving caller ownership."""
    policy = beta_policy.BetaPolicy(repo, cfg)
    await policy.ensure_open()
    await owned_session_context(repo, submission.player_id, submission.game_id)
    feedback_id = await repo.feedback.create(
        submission.player_id,
        submission.email,
        submission.game_id,
        submission.category,
        submission.message,
    )
    await repo.commit()
    return feedback_id
