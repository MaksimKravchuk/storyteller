"""Witness channels: aggression seen by guards, and player memories carried by scene NPCs.

Smashing an inanimate object has no NPC target, so the dialogue/retaliation
pipeline never fires; guards ten feet away stayed frozen. A per-turn
:class:`WitnessedAggression` record reaches the NPC turn prompt, and
:func:`bump_guard_moods` flips neutral guards to ``"threatened"`` — the only
accurate mood that is also in ``cast.dice.AGGRESSION_THRESHOLDS``
(``"alarmed"`` would silently no-op).

:func:`write_player_memory` owns every LOCAL ``PERSONAL_EXPERIENCE`` memory
about the player: overheard dialogue (verbatim, no LLM summariser), object
INTERACT witnesses, and :func:`cast.anachronism.record_encounter`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from cast import npc_common, scene_log
from knowledge import salience as salience_presets
from knowledge.memory import MemoryEvent, MemoryEventResult, record_player_learned_fact
from knowledge.memory_slots import MemorySlots
from knowledge.node import KnowledgeScope

if TYPE_CHECKING:
    from knowledge.memory import MemoryManager
    from models.game_state import GameState

WorkItem = tuple[Any, Any, str, Any]
DialogueEntry = dict[str, str]

GUARD_OCCUPATION_KEYWORDS: frozenset[str] = frozenset(
    (
        "guard",
        "watchman",
        "watch",
        "sentry",
        "centurion",
        "patrol",
        "legionary",
    ),
)

WITNESS_MOOD_THREATENED = "threatened"
WITNESS_KIND_OBJECT_SMASH = "object_smash"
WITNESS_KIND_NPC_ATTACK = "npc_attack"
_NEUTRAL_MOOD = "neutral"


class WitnessedAggression(BaseModel):
    """A per-turn record of aggressive player behaviour witnessed by NPCs.

    Attached to :class:`cast.schemas.turn_outputs.TurnOutputs` so it
    flows through the Director's turn pipeline. Frozen because the
    payload is a snapshot of a single turn and must not mutate between
    the object-interaction branch and the NPC-turn resolver.
    """

    model_config = ConfigDict(frozen=True)

    kind: str
    target: str
    location_id: UUID | None
    description: str


def is_guard_occupation(occupation: str | None) -> bool:
    """Return ``True`` when the occupation names a watcher-type role (case-insensitive substring)."""
    if not occupation:
        return False
    lowered = occupation.lower()
    return any(keyword in lowered for keyword in GUARD_OCCUPATION_KEYWORDS)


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
        return "{0}. {1}".format(action.rstrip("."), delta)
    return action or delta


def build_npc_attack_witness(
    target_name: str,
    player_action: str,
    location_id: UUID | None,
) -> WitnessedAggression:
    """Build a :class:`WitnessedAggression` for a physical attack on a scene NPC."""
    action = (player_action or "").strip() or "attacked"
    description = "{0} attacked {1}.".format(action.rstrip("."), target_name) if target_name else action
    return WitnessedAggression(
        kind=WITNESS_KIND_NPC_ATTACK,
        target=target_name,
        location_id=location_id,
        description=description,
    )


def _eligible_for_bump(npc: object) -> bool:
    """Return ``True`` when ``npc`` is a neutral-mood guard witness."""
    occupation = getattr(npc, "occupation", None)
    if not is_guard_occupation(occupation):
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


async def write_player_memory(
    memory_manager: MemoryManager,
    game_state: GameState,
    memory: PlayerMemory,
) -> MemoryEventResult:
    """Persist ``memory`` at the current scene's location as ``PERSONAL_EXPERIENCE`` nodes.

    LOCAL scope is what :meth:`KnowledgeQueryEngine.get_memories_held_by` returns;
    ``subject_id`` is the player's UUID.
    """
    scene = game_state.current_scene
    return await memory_manager.create_memory_from_event(
        MemoryEvent(
            event_description=memory.description,
            witness_ids=memory.witness_ids,
            scope=KnowledgeScope.LOCAL,
            location_id=scene.location_id if scene else None,
            game_time=game_state.game_clock,
            salience=memory.salience,
            slots=MemorySlots(subject=game_state.player.name, object=memory.object_name, action=memory.action),
            subject_id=game_state.player.uuid,
            tags=list(memory.tags),
        ),
    )


async def emit_witness_memories(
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
    memory_result = await write_player_memory(memory_manager, game_state, memory)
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
    return "{0} replied: {1}".format(speaker, reply)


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
    return '[overheard] You overheard the player tell {0}: "{1}". {2}'.format(
        targeted_names,
        player_action,
        responses,
    ).strip()


async def broadcast_cowitness_memories(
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
    memory_result = await write_player_memory(memory_manager, game_state, memory)
    record_player_learned_fact(game_state.player, memory_result.canonical_id)
