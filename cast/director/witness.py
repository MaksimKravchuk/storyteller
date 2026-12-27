"""Witness channels: aggression seen by guards, and player memories carried by scene NPCs.

Smashing an inanimate object has no NPC target, so the dialogue/retaliation
pipeline never fires; guards ten feet away stayed frozen. A per-turn
:class:`WitnessedAggression` record reaches the NPC turn prompt, and
:func:`publish_witnesses` flips neutral guards to ``"threatened"`` — the only
accurate mood that is also in ``cast.npc.dice.AGGRESSION_THRESHOLDS``
(``"alarmed"`` would silently no-op).

:func:`write_player_memory` owns every LOCAL ``PERSONAL_EXPERIENCE`` memory
about the player: overheard dialogue (verbatim, no LLM summariser), object
INTERACT witnesses. :func:`record_item_observations` keys separate memories by item UUID.
"""

from __future__ import annotations

from collections.abc import Iterable
from uuid import UUID

from cast.npc import common as npc_common
from cast.scene import log as scene_log
from cast.scene.observations import observations
from cast.schemas.turn_outputs import DialogueEntry, TurnOutputs
from cast.schemas.witness import (
    WITNESS_KIND_NPC_ATTACK,
    WITNESS_KIND_OBJECT_SMASH,
    WITNESS_MOOD_THREATENED,
    WitnessedAggression,
)
from knowledge import salience as salience_presets
from knowledge.memory import MemoryManager, record_player_learned_fact
from knowledge.memory_slots import MemoryEvent, MemoryEventResult, MemorySlots
from knowledge.node import KnowledgeScope
from models.game_state import GameState
from models.npc_card import NPCCard


def build_object_smash_witness(
    target: str,
    delta_text: str,
    player_action: str,
    location_id: UUID | None,
) -> WitnessedAggression:
    """Record an aggressive object INTERACT: the player's action, then what it did to the object."""
    return WitnessedAggression(
        kind=WITNESS_KIND_OBJECT_SMASH,
        target=target,
        location_id=location_id,
        description=f"{player_action.strip().rstrip('.')}. {delta_text.strip()}",
    )


def build_npc_attack_witness(target_name: str, player_action: str, location_id: UUID | None) -> WitnessedAggression:
    """Record a physical attack on a scene NPC."""
    return WitnessedAggression(
        kind=WITNESS_KIND_NPC_ATTACK,
        target=target_name,
        location_id=location_id,
        description=f"{player_action.strip().rstrip('.')} attacked {target_name}.",
    )


def publish_witnesses(
    game_state: GameState,
    raw_outputs: TurnOutputs,
    records: Iterable[WitnessedAggression],
) -> None:
    """Hand *records* to this turn's NPC prompts and alarm the guards on stage.

    Only exactly-``"neutral"`` guards change mood, so hostile guards are never de-escalated.
    """
    raw_outputs.witnessed_events.extend(records)
    for uid in npc_common.initialised_scene_witnesses(game_state):
        npc = game_state.npcs[uid]
        if npc_common.is_guard_occupation(npc.occupation) and npc.current_mood.lower() == "neutral":
            npc.current_mood = WITNESS_MOOD_THREATENED


def write_player_memory(
    memory_manager: MemoryManager,
    game_state: GameState,
    description: str,
    witness_ids: list[UUID],
    *,
    salience: float,
    action: str,
    object_name: str | None = None,
    tags: Iterable[str] = (),
) -> MemoryEventResult:
    """Persist a memory about the player at the current scene's location as ``PERSONAL_EXPERIENCE`` nodes.

    LOCAL scope is what :meth:`KnowledgeQueryEngine.get_memories_held_by` returns; ``action`` and
    ``object_name`` fill the structured slots (the subject is always the player).
    """
    scene = game_state.current_scene
    return memory_manager.create_memory_from_event(
        MemoryEvent(
            event_description=description,
            witness_ids=witness_ids,
            scope=KnowledgeScope.LOCAL,
            location_id=scene.location_id if scene else None,
            game_time=game_state.game_clock,
            salience=salience,
            slots=MemorySlots(subject=game_state.player.name, object=object_name, action=action),
            subject_id=game_state.player.uuid,
            tags=list(tags),
        ),
    )


def emit_witness_memories(
    memory_manager: MemoryManager,
    game_state: GameState,
    witness_ids: list[UUID],
    delta_text: str,
) -> None:
    """Broadcast a memory of an object INTERACT to initialised scene NPCs.

    No-op without witnesses or delta, so empty INTERACTs leave no ghost nodes.
    """
    if not witness_ids or not delta_text:
        return
    memory = write_player_memory(
        memory_manager,
        game_state,
        delta_text,
        witness_ids,
        salience=salience_presets.OBJECT_INTERACTION,
        action="interacted_with",
    )
    record_player_learned_fact(game_state.player, memory.canonical_id)
    scene_log.append_event(
        game_state,
        scene_log.WitnessedEvent(
            event_type="WITNESS",
            description=delta_text,
            witness_ids=witness_ids,
            already_persisted=True,
        ),
    )


def broadcast_cowitness_memories(
    memory_manager: MemoryManager,
    game_state: GameState,
    addressed: list[NPCCard],
    entries: list[DialogueEntry],
    player_action: str,
) -> None:
    """Give every scene NPC the player did not address a verbatim overheard-dialogue memory (no LLM call).

    The text names every addressed NPC so later queries can match speaker, listener or statement.
    """
    addressed_uuids = {npc.uuid for npc in addressed}
    witnesses = [uid for uid in npc_common.initialised_scene_witnesses(game_state) if uid not in addressed_uuids]
    if not addressed or not witnesses:
        return
    names = ", ".join(npc.name for npc in addressed)
    replies = " ".join(f"{entry.npc_name} replied: {entry.response}" for entry in entries)
    memory = write_player_memory(
        memory_manager,
        game_state,
        f'[overheard] You overheard the player tell {names}: "{player_action}". {replies}'.strip(),
        witnesses,
        salience=salience_presets.OVERHEARD,
        action="said",
        object_name=names,
    )
    record_player_learned_fact(game_state.player, memory.canonical_id)


def record_item_observations(manager: MemoryManager, gs: GameState, npc: NPCCard, inspection: str) -> None:
    """Remember evidence once per observer and level of detail, with no technical labels."""
    evidence = observations(gs, npc, inspection)
    if not evidence:
        return
    known = {(memory.subject_id, memory.text) for memory in gs.knowledge_graph.personal_memories_for(npc.uuid)}
    for item_id, description in evidence.items():
        if (item_id, description) in known:
            continue
        manager.create_memory_from_event(
            MemoryEvent(
                event_description=description,
                witness_ids=[npc.uuid],
                scope=KnowledgeScope.LOCAL,
                location_id=gs.current_scene.location_id if gs.current_scene else None,
                game_time=gs.game_clock,
                salience=salience_presets.ANACHRONISM_ENCOUNTER,
                slots=MemorySlots(action="observed"),
                subject_id=item_id,
                tags=["item_observation"],
            )
        )
