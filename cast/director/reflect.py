"""Phase 3 · Reflect: slow world bookkeeping that runs after the Narrator has streamed the turn.

Scene consolidation (the retired scene's log into long-term memory) and the
World Chronicler run concurrently; both are best-effort, so a failure never
loses a turn the player has already read. The engine persists the state after.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine

from loguru import logger

from cast._reliability_metrics import record_fallback
from cast.director.events import schedule_drafts
from cast.director.stage import Stage, Turn
from cast.npc.goal_resolution import apply_goal_drafts, apply_goal_updates
from cast.scene.log import consolidate_outgoing_scene
from cast.schemas.chronicler_response import ChroniclerResponse, WorldThreadUpdate
from models.scene import Scene
from models.world_state import WorldState, WorldThread


async def reflect(stage: Stage, turn: Turn) -> None:
    """Consolidate the retired scene and chronicle the world, concurrently."""
    jobs: list[Coroutine[None, None, None]] = []
    if turn.outgoing_scene is not None and turn.outgoing_log:
        jobs.append(_consolidate(stage, turn, turn.outgoing_scene))
    if turn.is_scene_entry:
        jobs.append(chronicle(stage, turn))
    await asyncio.gather(*jobs)


async def _consolidate(stage: Stage, turn: Turn, scene: Scene) -> None:
    """Persist the retired scene's action log snapshot as long-term memory."""
    try:
        await consolidate_outgoing_scene(stage.memory_manager, stage.game_state, scene, entries=turn.outgoing_log)
    except Exception:
        logger.exception(
            "Scene consolidation failed (location={}, log_entries={}); skipping enrichment for this scene",
            scene.location_id,
            len(turn.outgoing_log),
        )
        record_fallback("director", "scene_consolidation")


async def chronicle(stage: Stage, turn: Turn) -> None:
    """Ask the World Chronicler to advance threads, life goals, mood and offscreen events (once per turn)."""
    chronicler = stage.cast.world_chronicler
    if chronicler is None or turn.chronicled:
        return
    turn.chronicled = True
    gs = stage.game_state
    try:
        response: ChroniclerResponse = await chronicler.execute(
            input_data=turn.raw_outputs,
            context={"player_action": turn.player_action, "game_state": gs},
        )
    except Exception:
        logger.exception("World Chronicler failed (scene={}); world state unchanged this turn", gs.scene_number)
        record_fallback("director", "world_chronicler")
        return
    _apply_chronicle(stage, response)


def _apply_chronicle(stage: Stage, response: ChroniclerResponse) -> None:
    """Apply the Chronicler's drafts; unknown entity UUIDs are dropped so a hallucination cannot corrupt state."""
    gs = stage.game_state
    state = gs.world_state
    for draft in response.new_threads:
        state.threads.append(
            WorldThread(
                description=draft.description,
                category=draft.category,
                introduced_scene=gs.scene_number,
                involved_locations=[uid for uid in draft.involved_locations if uid in gs.locations],
                involved_npcs=[uid for uid in draft.involved_npcs if uid in gs.npcs],
                last_advanced_scene=gs.scene_number,
            ),
        )
    apply_thread_updates(state, response.thread_updates, gs.scene_number)
    # After threads, so a draft's ``source_thread_uuid`` already exists.
    apply_goal_drafts(gs.npcs, response.goal_drafts)
    apply_goal_updates(gs.npcs, response.goal_updates)
    if response.world_mood is not None:
        state.world_mood = response.world_mood
    state.last_chronicled_scene = gs.scene_number
    schedule_drafts(stage.event_manager, response.scheduled_events, now=gs.game_clock)


def apply_thread_updates(state: WorldState, updates: list[WorldThreadUpdate], current_scene: int) -> None:
    """Apply chronicler thread updates in place.

    Unknown UUIDs are ignored so a hallucinating Chronicler cannot corrupt
    threads; a ``None`` status still bumps ``last_advanced_scene``.
    """
    by_uuid = {thread.uuid: thread for thread in state.threads}
    for update in updates:
        thread = by_uuid.get(update.thread_uuid)
        if thread is None:
            continue
        if update.status is not None:
            thread.status = update.status
        thread.last_advanced_scene = current_scene
