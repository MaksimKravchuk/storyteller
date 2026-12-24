"""Resolve INTERACT turns on pure scene objects through the World Reactor and commit the effects.

Without it "break the window" left no narration, no persistent state and no
witnesses, and the next visit regenerated a pristine scene. The reactor runs
concurrently per target; every commit (object state, inventory, delayed
events, witness memories) is synchronous, in target order.
"""

from __future__ import annotations

import asyncio

from loguru import logger

from cast.director.stage import Stage
from cast.director.witness import emit_witness_memories
from cast.npc.common import initialised_scene_witnesses
from cast.schemas.chronicler_response import ScheduledEventDraft
from cast.schemas.world_effect import WorldEffect, WorldEffectResult
from knowledge.scene_state import record_scene_delta
from llm.turn_event_logger import record_turn_event
from models.game_state import GameState

# Smallest positive offset so ``EventManager.advance_time`` (which fires ``prev < completes_at <= now``)
# always resolves a zero/negative LLM delay on the very next turn (matches EXAMINE's 0.01h step).
_MIN_DELAY_HOURS = 0.01


async def apply_world_effects(stage: Stage, object_targets: list[str], player_action: str) -> WorldEffectResult:
    """Run the World Reactor on every object target, then commit each effect.

    Returns narrations (for ``TurnOutputs.object_interactions``) and the deltas aligned with
    ``object_targets`` (for the witness broadcast). No-op without targets or a reactor.
    """
    reactor = stage.cast.world_reactor
    if not object_targets or reactor is None:
        return WorldEffectResult(narrations=[], deltas=[])
    gs = stage.game_state
    effects: list[WorldEffect] = list(
        await asyncio.gather(
            *(
                reactor.execute(input_data=target, context={"game_state": gs, "player_action": player_action})
                for target in object_targets
            ),
        ),
    )
    for target, effect in zip(object_targets, effects, strict=False):
        _commit_effect(stage, target, effect, player_action)
    return WorldEffectResult(
        narrations=[outcome.narration for outcome in effects if outcome.narration],
        deltas=[outcome.delta for outcome in effects],
    )


def _commit_effect(stage: Stage, object_key: str, effect: WorldEffect, player_action: str) -> None:
    """Persist one effect: object state, inventory, delayed events, the admin turn event and witness memories."""
    gs = stage.game_state
    _persist_delta(gs, object_key, effect.delta)
    _apply_inventory(gs, effect)
    _schedule_delayed_events(stage, effect)
    record_turn_event(
        "object_interaction",
        {
            "object_name": object_key,
            "player_action": player_action,
            "narration": effect.narration,
            "delta": effect.delta,
        },
    )
    emit_witness_memories(stage.memory_manager, gs, initialised_scene_witnesses(gs), effect.delta)


def _persist_delta(game_state: GameState, object_key: str, delta_text: str) -> None:
    """Write a non-empty delta to the ``scene_state`` node and ``Location.object_states`` under one guard.

    Both sinks move together so the Narrator's ``Prior damage:`` line matches persisted changes.
    """
    scene = game_state.current_scene
    if not delta_text or not object_key or scene is None:
        return
    record_scene_delta(
        game_state.knowledge_graph,
        location_id=scene.location_id,
        delta_text=delta_text,
        game_time=game_state.game_clock,
    )
    location = game_state.locations.get(scene.location_id)
    if location is None:
        logger.warning(
            "_persist_delta: scene.location_id={0} not in game_state.locations; typed channel skipped",
            scene.location_id,
        )
        return
    location.record_object_state(object_key, delta_text)


def _apply_inventory(game_state: GameState, effect: WorldEffect) -> None:
    """Add gained items and drop lost ones (case-insensitive name match; unknown names are ignored)."""
    inventory = game_state.player.inventory
    for lost in effect.inventory_remove:
        wanted = lost.strip().lower()
        match = next((carried for carried in inventory if carried.lower() == wanted), None)
        if match is not None:
            inventory.remove(match)
    inventory.extend(gained.strip() for gained in effect.inventory_add if gained.strip())


def _schedule_delayed_events(stage: Stage, effect: WorldEffect) -> None:
    """Schedule delayed consequences as LOCAL timeline events at the scene's place."""
    scene = stage.game_state.current_scene
    if not effect.delayed_events or scene is None:
        return
    drafts = [
        ScheduledEventDraft(
            name=draft.name,
            hours_from_now=max(draft.hours_from_now, _MIN_DELAY_HOURS),
            location_id=scene.location_id,
            scope="local",
            on_complete_description=draft.on_complete_description,
        )
        for draft in effect.delayed_events
    ]
    stage.events.schedule_drafts(drafts, now=stage.game_state.game_clock)
