"""Business logic for the web interface: game lifecycle, turns, and beta feedback."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from loguru import logger

from config import Config
from db.repository import GameRepository
from defaults.entitlements import DEFAULT_USER_PLAN
from engine.game_engine import GameEngine
from engine.session_ops import begin_session, restore_engine_with_admin_settings, resume_session
from interfaces.web import beta_policy, playbill, player_gestures, runtime, schemas, transcript, views
from interfaces.web.auth import PlayerFeedbackContext
from interfaces.web.errors import (
    GameNotFoundError,
    GameStartFailedError,
    GameStartUnavailableError,
    is_provider_auth_error,
)
from models.player_character_input import PlayerCharacterInput

_DEFAULT_LANGUAGE = "English"


@dataclass(frozen=True)
class StartGameParams:
    player_id: str
    setting: str
    language: str
    plan: str = DEFAULT_USER_PLAN
    character: schemas.CharacterCreationInput | None = None
    mature_content: bool = False


def player_cfg(cfg: Config, mature_content: bool) -> Config:
    """Return ``cfg`` with the player's 18+ opt-in applied to content moderation."""
    return cfg.model_copy(update={"safety_mature_content": True}) if mature_content else cfg


def snapshot_from_engine(engine: GameEngine, language: str = _DEFAULT_LANGUAGE) -> schemas.GameSnapshot:
    """Build a ``schemas.GameSnapshot`` view from a fully-initialised engine."""
    game_state, _, _ = engine.assert_running()
    return schemas.GameSnapshot(
        game_id=str(game_state.uuid),
        setting=game_state.setting.name,
        language=language,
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


def _to_engine_character(character: schemas.CharacterCreationInput | None) -> PlayerCharacterInput | None:
    """Convert the request's character; ``None`` for a blank one keeps the engine's anonymous defaults."""
    if character is None or not (character.name or character.appearance or character.inventory):
        return None
    return PlayerCharacterInput(
        name=character.name, appearance=character.appearance, inventory=list(character.inventory)
    )


async def snapshot_for_session(
    repo: GameRepository,
    cfg: Config,
    session_row: dict[str, Any],
) -> schemas.GameSnapshot | None:
    """Restore the engine for a session row and snapshot it, or ``None`` when no saved state exists."""
    loaded = await repo.load_game_state(session_row["id"])
    if loaded is None:
        return None
    language = session_language(session_row)
    return snapshot_from_engine(await restore_engine_with_admin_settings(repo, cfg, loaded, language), language)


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


async def start_game_for_player(
    repo: GameRepository,
    cfg: Config,
    start_request: StartGameParams,
) -> schemas.GameSnapshot:
    """Create a fresh session for this web player and return the opening snapshot."""
    player_id, language = start_request.player_id, start_request.language
    async with beta_policy.player_lock(player_id):
        policy = beta_policy.BetaPolicy(repo, cfg)
        await policy.ensure_open()
        await policy.ensure_active_game_quota(player_id, start_request.plan)
        session_id = (await repo.sessions.create_web(player_id))["id"]
        engine = await begin_session(repo, player_cfg(cfg, start_request.mature_content), session_id, language)
        # Committed before any paid LLM call so a failed start can still log its spend against this session.
        await repo.commit()
        try:
            character = _to_engine_character(start_request.character)
            await runtime.start_and_persist(repo, session_id, player_id, engine, start_request.setting, character)
        except Exception as exc:
            logger.exception("Failed to start web game for player {}", player_id)
            if is_provider_auth_error(exc):
                raise GameStartUnavailableError("LLM provider credentials rejected game start") from exc
            raise GameStartFailedError("Game start failed at runtime") from exc
        await playbill.save_playbill(repo, session_id, engine.assert_running()[0])
        await repo.sessions.update(session_id, state="playing", language=language)
        await repo.commit()
        return snapshot_from_engine(engine, language)


async def process_turn_for_player(
    repo: GameRepository,
    cfg: Config,
    player: PlayerFeedbackContext,
    game_id: str,
    request: schemas.ActionRequest,
) -> schemas.ActionResponse:
    """Process a free-text action or a structured gesture on an existing game.

    Raises ``GameNotFoundError`` (404, never leaking existence) when the player does not own ``game_id``.
    """
    player_id = player.player_id
    async with beta_policy.player_lock(player_id):
        policy = beta_policy.BetaPolicy(repo, cfg)
        await policy.ensure_open()
        await policy.ensure_turn_quota(player_id, player.plan)
        session_id, language = await owned_session_context(repo, player_id, game_id)
        engine = await resume_session(repo, player_cfg(cfg, player.mature_content), session_id, language)
        if engine is None:
            raise GameNotFoundError(player_id)
        selected_item_id = None
        if request.gesture is None:
            # schemas.ActionRequest guarantees a non-blank action whenever no gesture is set.
            action = request.action or ""
        else:
            action = player_gestures.compose_player_gesture(engine.assert_running()[0], language, request.gesture)
            if request.gesture.entity_kind == "item" and request.gesture.intent == "examine":
                selected_item_id = request.gesture.entity_id
        return await runtime.act_and_persist(
            repo, session_id, player_id, engine, action, language, selected_item_id=selected_item_id
        )


async def submit_beta_feedback(
    repo: GameRepository,
    cfg: Config,
    player: PlayerFeedbackContext,
    game_id: str,
    request: schemas.FeedbackRequest,
) -> str:
    """Store feedback for a game only after proving caller ownership."""
    await beta_policy.BetaPolicy(repo, cfg).ensure_open()
    await owned_session_context(repo, player.player_id, game_id)
    feedback_id = await repo.feedback.create(player.player_id, player.email, game_id, request.category, request.message)
    await repo.commit()
    return feedback_id
