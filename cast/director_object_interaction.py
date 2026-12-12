"""Object-interaction routing for INTERACT turns whose targets are pure objects.

Without it "break the window" left no narration, no persistent state and no
witnesses, and the next visit regenerated a pristine scene. Each target goes
to the ItemGenerator in ``"interact"`` mode; non-empty deltas persist for
future Scene Builder rebuilds, and every initialised scene NPC gets a
witness memory.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from loguru import logger

from cast.director_witness import emit_witness_memories
from cast.npc_common import initialised_scene_witnesses
from cast.schemas.responses import ObjectInteractionResponse, ObjectInteractionResult
from knowledge.scene_state import record_scene_delta
from llm.turn_event_logger import record_turn_event

if TYPE_CHECKING:
    from knowledge.memory import MemoryManager
    from models.game_state import GameState

_SCENE_DESC_PREVIEW = 200


def scene_hint(game_state: GameState) -> str:
    """Return the short scene-description preview fed into the LLM prompt."""
    scene = game_state.current_scene
    if scene is None:
        return "unknown location"
    return scene.description[:_SCENE_DESC_PREVIEW]


async def _run_single_interaction(
    item_generator: Any,
    object_name: str,
    player_action: str,
    game_state: GameState,
) -> ObjectInteractionResponse:
    """Dispatch one object target to the ItemGenerator in interact mode."""
    return await item_generator.execute(
        input_data=object_name,
        context={
            "mode": "interact",
            "game_state": game_state,
            "player_action": player_action,
            "context_hint": scene_hint(game_state),
        },
    )


def _persist_delta(
    game_state: GameState,
    object_key: str,
    delta_text: str,
) -> None:
    """Persist a non-empty delta for ``object_key`` at the current location.

    Writes the ``scene_state`` node and ``Location.object_states`` under one
    guard so the Narrator's ``Prior damage:`` line matches persisted changes.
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


def _persist_and_record(
    game_state: GameState,
    object_targets: list[str],
    player_action: str,
    responses: list[ObjectInteractionResponse],
) -> None:
    """Write deltas to both persistence sinks *and* emit one turn event per target."""
    for object_key, resp in zip(object_targets, responses):
        _persist_delta(game_state, object_key, resp.delta)
        record_turn_event(
            "object_interaction",
            {
                "object_name": object_key,
                "player_action": player_action,
                "narration": resp.narration,
                "delta": resp.delta,
            },
        )


async def apply_object_interactions(
    item_generator: Any,
    object_targets: list[str],
    player_action: str,
    game_state: GameState,
    memory_manager: MemoryManager,
) -> ObjectInteractionResult:
    """Resolve every object target in the INTERACT plan concurrently.

    Returns narrations (for ``TurnOutputs.object_interactions``) and the parallel
    delta list (for the witness broadcast). No-op without targets or an ItemGenerator.
    """
    if not object_targets or item_generator is None:
        return ObjectInteractionResult(narrations=[], deltas=[])
    responses: list[ObjectInteractionResponse] = list(
        await asyncio.gather(
            *(_run_single_interaction(item_generator, target, player_action, game_state) for target in object_targets),
        ),
    )
    deltas = [resp.delta for resp in responses]
    _persist_and_record(game_state, object_targets, player_action, responses)
    witnesses = initialised_scene_witnesses(game_state)
    await asyncio.gather(
        *(emit_witness_memories(memory_manager, game_state, witnesses, delta) for delta in deltas),
    )
    narrations = [resp.narration for resp in responses if resp.narration]
    return ObjectInteractionResult(narrations=narrations, deltas=deltas)
