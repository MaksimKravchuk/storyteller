"""Producer-side wiring for the per-scene action log.

The combat and object-witness hooks write their own long-term node and
must also drop a scene-log entry flagged ``already_persisted=True`` so
scene-end consolidation (phase 2) does not double-write the same event.
The dialogue hook is covered in ``test_director_dialogue_memory.py``.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import allure

from cast.director.witness import emit_witness_memories
from cast.npc.combat import CombatEvent, OutcomeKind, persist_combat_memory
from knowledge.memory import MemoryManager
from models.npc_card import NPCCard
from models.scene_action_log import ActorKind
from tests.director_helpers import make_game_state, make_uuid

pytestmark = [
    allure.epic("NPC short-term memory"),
    allure.feature("Scene-log producer wiring"),
]


@allure.story("Combat de-dup")
@allure.title("persist_combat_memory leaves one already_persisted COMBAT_WITNESS scene-log entry")
def test_combat_hook_appends_already_persisted_event() -> None:
    actor = NPCCard(name="Brutus", occupation="legionary")
    target = NPCCard(name="Marcus", occupation="merchant")
    game_state = make_game_state()
    memory_manager = AsyncMock(spec=MemoryManager)

    persist_combat_memory(
        memory_manager,
        CombatEvent(actor=actor, target=target, new_value="wounded", kind=OutcomeKind.PHYSICAL),
        game_state,
    )

    memory_manager.create_memory_from_event.assert_called_once()
    events = [entry for entry in game_state.scene_action_log if entry.actor_kind == ActorKind.EVENT]
    assert len(events) == 1
    assert events[0].action_type == "COMBAT_WITNESS"
    assert events[0].metadata.get("already_persisted") is True
    assert events[0].target_uuid == target.uuid
    assert "Brutus" in events[0].description
    assert "wounded" in events[0].description


@allure.story("Witness de-dup")
@allure.title("emit_witness_memories leaves one already_persisted WITNESS scene-log entry")
def test_witness_hook_appends_already_persisted_event() -> None:
    game_state = make_game_state()
    memory_manager = AsyncMock(spec=MemoryManager)
    memory_manager.create_memory_from_event = MagicMock(
        return_value=MagicMock(canonical_id=make_uuid("fact")),
    )

    emit_witness_memories(
        memory_manager,
        game_state,
        [make_uuid("guard")],
        "The front shutter hangs splintered and broken.",
    )

    memory_manager.create_memory_from_event.assert_called_once()
    events = [entry for entry in game_state.scene_action_log if entry.actor_kind == ActorKind.EVENT]
    assert len(events) == 1
    assert events[0].action_type == "WITNESS"
    assert events[0].metadata.get("already_persisted") is True


@allure.story("Witness de-dup")
@allure.title("A no-op witness broadcast (no witnesses) writes no node and appends nothing")
def test_witness_hook_no_witnesses_is_a_no_op() -> None:
    game_state = make_game_state()
    memory_manager = AsyncMock(spec=MemoryManager)

    emit_witness_memories(memory_manager, game_state, [], "ignored")

    memory_manager.create_memory_from_event.assert_not_called()
    assert game_state.scene_action_log == []
