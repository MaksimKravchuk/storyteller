"""Witness channels: aggression seen by guards, and player memories carried by scene NPCs.

Smashing an inanimate object has no NPC target, so the dialogue/retaliation
pipeline never fires; guards ten feet away stayed frozen. A per-turn
:class:`WitnessedAggression` record reaches the NPC turn prompt, and
:func:`bump_guard_moods` flips neutral guards to ``"threatened"`` — the only
accurate mood that is also in ``cast.npc.dice.AGGRESSION_THRESHOLDS``
(``"alarmed"`` would silently no-op).

:func:`write_player_memory` owns every LOCAL ``PERSONAL_EXPERIENCE`` memory
about the player: overheard dialogue (verbatim, no LLM summariser), object
INTERACT witnesses, and :func:`record_anachronism_encounter`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from uuid import UUID

from cast.npc import common as npc_common
from cast.performers.anachronism import perceived_action
from cast.scene import log as scene_log
from cast.schemas.witness import (
    WITNESS_KIND_NPC_ATTACK,
    WITNESS_KIND_OBJECT_SMASH,
    WITNESS_MOOD_THREATENED,
    WitnessedAggression,
)
from knowledge import memory_slots as slots_mod
from knowledge import node as node_mod
from knowledge import salience as salience_presets
from knowledge.memory import MemoryEvent, MemoryEventResult, MemoryManager, record_player_learned_fact

if TYPE_CHECKING:
    from cast.schemas import responses as response_schemas
    from cast.schemas import turn_outputs
    from models.game_state import GameState

WorkItem = tuple[Any, Any, str, Any]
DialogueEntry = dict[str, str]

_NEUTRAL_MOOD = "neutral"


def build_object_smash_witness(
    target: str,
    delta_text: str,
    player_action: str,
    location_id: UUID | None,
) -> WitnessedAggression:
    """Build a :class:`WitnessedAggression` for an aggressive object INTERACT.

    Prefixes the ItemGenerator delta prose with the player action so the NPC
    prompt sees both intent and result.
    """
    description = _format_witness_description(player_action, delta_text)
    return WitnessedAggression(
        kind=WITNESS_KIND_OBJECT_SMASH,
        target=target,
        location_id=location_id,
        description=description,
    )


def _format_witness_description(player_action: str, delta_text: str) -> str:
    """Combine the player action and the object delta into a prompt line."""
    action = (player_action or "").strip()
    delta = (delta_text or "").strip()
    if action and delta:
        return "{}. {}".format(action.rstrip("."), delta)
    return action or delta


def build_npc_attack_witness(
    target_name: str,
    player_action: str,
    location_id: UUID | None,
) -> WitnessedAggression:
    """Build a :class:`WitnessedAggression` for a physical attack on a scene NPC."""
    action = (player_action or "").strip() or "attacked"
    description = "{} attacked {}.".format(action.rstrip("."), target_name) if target_name else action
    return WitnessedAggression(
        kind=WITNESS_KIND_NPC_ATTACK,
        target=target_name,
        location_id=location_id,
        description=description,
    )


def _eligible_for_bump(npc: object) -> bool:
    """Return ``True`` when ``npc`` is a neutral-mood guard witness."""
    occupation = getattr(npc, "occupation", None)
    if not npc_common.is_guard_occupation(occupation):
        return False
    current = getattr(npc, "current_mood", "") or ""
    return current.lower() == _NEUTRAL_MOOD


def bump_guard_moods(
    game_state: GameState,
    witness_uuids: list[UUID],
    new_mood: str = WITNESS_MOOD_THREATENED,
) -> list[UUID]:
    """Flip ``current_mood`` to ``new_mood`` for neutral guard witnesses; return the bumped UUIDs.

    Only exactly-``"neutral"`` guards change, so hostile guards are never de-escalated.
    """
    bumped: list[UUID] = []
    for uuid in witness_uuids:
        npc = game_state.npcs.get(uuid)
        if npc is None or not _eligible_for_bump(npc):
            continue
        npc.current_mood = new_mood
        bumped.append(uuid)
    return bumped


def publish_witnesses(
    game_state: GameState,
    raw_outputs: turn_outputs.TurnOutputs,
    build_records: Callable[[UUID | None], list[WitnessedAggression]],
) -> None:
    """Broadcast :class:`WitnessedAggression` records into the turn and bump neutral guard witnesses.

    Records reach the same-turn NPC prompt. An attacked NPC target is already past
    ``"neutral"``, so :func:`bump_guard_moods` skips it.
    """
    scene = game_state.current_scene
    if scene is None:
        return
    raw_outputs.witnessed_events.extend(build_records(scene.location_id))
    if raw_outputs.witnessed_events:
        guards = [
            uuid
            for uuid in npc_common.initialised_scene_witnesses(game_state)
            if npc_common.is_guard_occupation(game_state.npcs[uuid].occupation)
        ]
        bump_guard_moods(game_state, guards)


@dataclass(frozen=True)
class PlayerMemory:
    """One LOCAL memory about the player, held by ``witness_ids``.

    ``action`` / ``object_name`` fill the structured slots (subject is
    always the player); ``tags`` are concept identifiers.
    """

    description: str
    witness_ids: list[UUID]
    salience: float
    action: str
    object_name: str | None = None
    tags: list[str] = field(default_factory=list)


def write_player_memory(
    memory_manager: MemoryManager,
    game_state: GameState,
    memory: PlayerMemory,
) -> MemoryEventResult:
    """Persist ``memory`` at the current scene's location as ``PERSONAL_EXPERIENCE`` nodes.

    LOCAL scope is what :meth:`KnowledgeQueryEngine.get_memories_held_by` returns;
    ``subject_id`` is the player's UUID.
    """
    scene = game_state.current_scene
    return memory_manager.create_memory_from_event(
        MemoryEvent(
            event_description=memory.description,
            witness_ids=memory.witness_ids,
            scope=node_mod.KnowledgeScope.LOCAL,
            location_id=scene.location_id if scene else None,
            game_time=game_state.game_clock,
            salience=memory.salience,
            slots=slots_mod.MemorySlots(
                subject=game_state.player.name, object=memory.object_name, action=memory.action
            ),
            subject_id=game_state.player.uuid,
            tags=list(memory.tags),
        ),
    )


def emit_witness_memories(
    memory_manager: MemoryManager,
    game_state: GameState,
    witness_ids: list[UUID],
    delta_text: str,
) -> None:
    """Broadcast a ``PERSONAL_EXPERIENCE`` memory of an object INTERACT to initialised scene NPCs.

    No-op without witnesses or delta, so empty INTERACTs leave no ghost nodes.
    """
    if not witness_ids or not delta_text:
        return
    memory = PlayerMemory(
        description=delta_text,
        witness_ids=witness_ids,
        salience=salience_presets.OBJECT_INTERACTION,
        action="interacted_with",
    )
    memory_result = write_player_memory(memory_manager, game_state, memory)
    record_player_learned_fact(game_state.player, memory_result.canonical_id)
    scene_log.append_event(
        game_state,
        scene_log.WitnessedEvent(
            event_type="WITNESS",
            description=delta_text,
            witness_ids=witness_ids,
            already_persisted=True,
        ),
    )


def cowitness_uuids(targeted_uuids: set[UUID], game_state: GameState) -> list[UUID]:
    """Return UUIDs of initialised scene NPCs who aren't the dialogue targets."""
    return [uid for uid in npc_common.initialised_scene_witnesses(game_state) if uid not in targeted_uuids]


def _render_reply(entry: DialogueEntry) -> str:
    """Render a single dialogue entry as ``"<name> replied: <text>"``."""
    speaker = entry.get("npc_name", "")
    reply = entry.get("response", "")
    return f"{speaker} replied: {reply}"


def format_overheard_text(
    player_action: str,
    work_items: list[WorkItem],
    dialogue_entries: list[DialogueEntry],
) -> str:
    """Render the raw transcript a co-witness would carry away from the scene.

    Names every targeted NPC so later queries can match speaker, listener or statement.
    """
    targeted_names = ", ".join(wi[0].name for wi in work_items) or "someone"
    responses = " ".join(_render_reply(entry) for entry in dialogue_entries)
    return f'[overheard] You overheard the player tell {targeted_names}: "{player_action}". {responses}'.strip()


def broadcast_cowitness_memories(
    work_items: list[WorkItem],
    dialogue_entries: list[DialogueEntry],
    player_action: str,
    game_state: GameState,
    memory_manager: MemoryManager,
) -> None:
    """Emit a verbatim overheard-dialogue memory for every non-targeted scene NPC.

    No LLM call; no-op when no dialogue was produced this turn.
    """
    if not work_items or not dialogue_entries:
        return
    targeted_uuids = {wi[0].uuid for wi in work_items}
    witnesses = cowitness_uuids(targeted_uuids, game_state)
    if not witnesses:
        return
    # Slots: the player said something to the joined targeted-NPC names;
    # the witness identity is encoded by the ``WITNESSED`` edge.
    targeted_names = ", ".join(wi[0].name for wi in work_items)
    memory = PlayerMemory(
        description=format_overheard_text(player_action, work_items, dialogue_entries),
        witness_ids=witnesses,
        salience=salience_presets.OVERHEARD,
        action="said",
        object_name=targeted_names or None,
    )
    memory_result = write_player_memory(memory_manager, game_state, memory)
    record_player_learned_fact(game_state.player, memory_result.canonical_id)


def record_anachronism_encounter(
    memory_manager: Any,
    game_state: GameState,
    assessment: response_schemas.AnachronismAssessment | None,
    player_action: str,
    npc_uuids: list[Any],
) -> None:
    """Give each addressed NPC a memory of the out-of-era encounter, tagged by concept."""
    if assessment is None or not npc_uuids:
        return
    memory = PlayerMemory(
        description=perceived_action(assessment, player_action),
        witness_ids=npc_uuids,
        salience=salience_presets.ANACHRONISM_ENCOUNTER,
        action="said",
        tags=list(assessment.unfamiliar_concepts),
    )
    write_player_memory(memory_manager, game_state, memory)
