"""Phase 3 · Reflect: slow world bookkeeping that runs after the Narrator has streamed the turn.

Scene consolidation (the retired scene's log into long-term memory) and the
World Chronicler run concurrently; both are best-effort, so a failure never
loses a turn the player has already read. The engine persists the state after.
"""

from __future__ import annotations

import asyncio

from loguru import logger

from cast import _reliability_metrics as reliability_metrics
from cast.director.stage import Stage, Turn
from cast.npc import goal_resolution as chronicler_goals
from cast.scene import log as scene_log
from cast.schemas import chronicler_response as chronicler_schema
from models import world_state as world_state_mod

_AGENT = "director"


async def reflect(stage: Stage, turn: Turn) -> None:
    """Consolidate the retired scene and chronicle the world, concurrently."""
    jobs = []
    if turn.outgoing_scene is not None and turn.outgoing_log:
        jobs.append(_consolidate_outgoing_scene(stage, turn))
    if turn.is_scene_entry:
        jobs.append(chronicle(stage, turn))
    await asyncio.gather(*jobs)


async def chronicle(stage: Stage, turn: Turn) -> None:
    """Ask the World Chronicler to advance threads, life goals, mood and offscreen events (once per turn)."""
    chronicler = stage.cast.world_chronicler
    if chronicler is None or turn.chronicled:
        return
    turn.chronicled = True
    gs = stage.game_state
    try:
        response: chronicler_schema.ChroniclerResponse = await chronicler.execute(
            input_data=turn.raw_outputs,
            context={"player_action": turn.player_action, "game_state": gs},
        )
    except Exception:
        logger.exception("World Chronicler failed (scene={}); world state unchanged this turn", gs.scene_number)
        reliability_metrics.record_fallback(_AGENT, "world_chronicler")
        return
    _apply_chronicle(stage, response)


async def _consolidate_outgoing_scene(stage: Stage, turn: Turn) -> None:
    """Persist the retired scene's action log snapshot as long-term memory."""
    try:
        await scene_log.consolidate_outgoing_scene(
            stage.memory_manager,
            stage.game_state,
            turn.outgoing_scene,
            entries=turn.outgoing_log,
        )
    except Exception:
        logger.exception(
            "Scene consolidation failed (location={}, log_entries={}); skipping enrichment for this scene",
            getattr(turn.outgoing_scene, "location_id", None),
            len(turn.outgoing_log),
        )
        reliability_metrics.record_fallback(_AGENT, "scene_consolidation")


def _apply_chronicle(stage: Stage, response: chronicler_schema.ChroniclerResponse) -> None:
    """Apply the Chronicler's drafts; unknown entity UUIDs are dropped so a hallucination cannot corrupt state.

    Offscreen events go through :meth:`EventProcessor.schedule_drafts` so the timeline boundary
    stays inside :mod:`cast.director.events`.
    """
    gs = stage.game_state
    state = gs.world_state
    scene_number = gs.scene_number
    for draft in response.new_threads:
        state.threads.append(
            world_state_mod.WorldThread(
                description=draft.description,
                category=draft.category,
                introduced_scene=scene_number,
                involved_locations=[loc_id for loc_id in draft.involved_locations if loc_id in gs.locations],
                involved_npcs=[npc_uuid for npc_uuid in draft.involved_npcs if npc_uuid in gs.npcs],
                last_advanced_scene=scene_number,
            ),
        )
    apply_thread_updates(state, response.thread_updates, scene_number)
    # After threads, so a draft's ``source_thread_uuid`` already exists.
    chronicler_goals.apply_goal_drafts(gs.npcs, response.goal_drafts)
    chronicler_goals.apply_goal_updates(gs.npcs, response.goal_updates)
    if response.world_mood is not None:
        state.world_mood = response.world_mood
    state.last_chronicled_scene = scene_number
    if response.scheduled_events:
        stage.events.schedule_drafts(response.scheduled_events, now=gs.game_clock)


def apply_thread_updates(
    state: world_state_mod.WorldState,
    updates: list[chronicler_schema.WorldThreadUpdate],
    current_scene: int,
) -> None:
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
