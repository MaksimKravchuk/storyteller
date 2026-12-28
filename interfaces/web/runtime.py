"""Runtime helpers for web game start and turn persistence."""

from __future__ import annotations

from db.repository import GameRepository
from engine.game_engine import GameEngine
from engine.session_ops import persist_engine_state
from interfaces.web.errors import GameStartUnavailableError, is_provider_auth_error
from interfaces.web.schemas import ActionResponse
from interfaces.web.transcript import player_visible_turn_count, render_narrator_html, render_player_html
from interfaces.web.views import build_character_info, build_world_view
from llm.call_logger import get_and_clear_buffer
from models.player_character_input import PlayerCharacterInput


async def start_and_persist(
    repo: GameRepository,
    session_id: str,
    user_id: str,
    engine: GameEngine,
    setting: str,
    character: PlayerCharacterInput | None,
) -> None:
    """Run ``start_game`` and persist the resulting state; on failure keep only the spend."""
    try:
        await engine.start_game(setting, character=character)
        await persist_engine_state(repo, session_id, engine, turn_number=None, user_id=user_id)
    except Exception:
        await repo.rollback()
        # Hide the half-built session so the player's previous game stays current.
        await repo.sessions.archive(session_id)
        await _commit_failed_spend(repo, user_id)
        raise


async def act_and_persist(
    repo: GameRepository,
    session_id: str,
    user_id: str,
    engine: GameEngine,
    action: str,
    language: str,
    *,
    selected_item_id: str | None = None,
) -> ActionResponse:
    """Run a player action through the engine and persist the new state; on failure keep only the spend."""
    try:
        narration = await _process_action(engine, action, selected_item_id)
        game_state, _, _ = engine.assert_running()
        await persist_engine_state(repo, session_id, engine, turn_number=game_state.turn_count, user_id=user_id)
        await repo.commit()
    except Exception:
        await repo.rollback()
        await _commit_failed_spend(repo, user_id)
        raise
    return ActionResponse(
        narration=narration,
        narration_html=render_narrator_html(narration, game_state.last_visible_entities, language),
        action_html=render_player_html(action),
        turn_count=player_visible_turn_count(game_state.conversation_log),
        character=build_character_info(game_state),
        world=build_world_view(game_state),
    )


async def _process_action(engine: GameEngine, action: str, selected_item_id: str | None) -> str:
    try:
        return await engine.process_action(action, selected_item_id=selected_item_id)
    except Exception as exc:
        if is_provider_auth_error(exc):
            raise GameStartUnavailableError("LLM provider credentials rejected player action") from exc
        raise


async def _commit_failed_spend(repo: GameRepository, user_id: str) -> None:
    """Commit a rolled-back turn's buffered AI call logs so the budget gate sees the spend.

    Saved without a turn number: turn quotas count only numbered (successful) turns.
    """
    ai_logs = get_and_clear_buffer()
    if ai_logs:
        await repo.ai_logs.save(ai_logs, turn_number=None, user_id=user_id)
    await repo.commit()
