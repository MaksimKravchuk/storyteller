"""Proximity witness broadcast for aggression against inanimate objects (KER-18).

When the player smashes a shutter, a window, or any other inanimate
target in view of watchmen NPCs, the ordinary dialogue / retaliation
pipeline never fires — there is no NPC target, so no mood flip is
observed and :class:`cast.director_retaliation.RetaliationHandler`
silently skips the witnesses. This left guards standing ten feet away
frozen through repeated vandalism in the Ancient Rome playtest.

This module adds a lightweight per-turn channel for "someone watched
you do this":

* :class:`WitnessedAggression` is a frozen Pydantic record that flows
  through :class:`cast.schemas.turn_outputs.TurnOutputs` so it reaches
  the NPC turn prompt and can be asserted in tests.
* :func:`build_object_smash_witness` constructs one from the existing
  ``ItemGenerator`` delta text and the player action string.
* :func:`is_guard_occupation` classifies an NPC card as a watcher by
  matching occupation substrings against
  :data:`GUARD_OCCUPATION_KEYWORDS`.
* :func:`bump_guard_moods` flips neutral-mood guard witnesses to
  ``"threatened"`` so the existing aggression-roll pipeline (see
  ``cast/dice.py::AGGRESSION_THRESHOLDS``) wakes up on subsequent
  turns without a bespoke retaliation call. ``"threatened"`` is the
  only semantically accurate mood that is also a registered aggression
  threshold — ``"alarmed"`` is deliberately avoided because it is
  absent from ``AGGRESSION_THRESHOLDS`` and would silently no-op.

It also owns every LOCAL ``PERSONAL_EXPERIENCE`` memory *about the player*
that scene NPCs carry away (:func:`write_player_memory`), used by:

* :func:`broadcast_cowitness_memories` (KER-11) — non-targeted scene NPCs
  overhear the player talking to someone else; the raw transcript is
  stored verbatim, no LLM summariser.
* :func:`emit_witness_memories` — every initialised scene NPC remembers an
  INTERACT that changed an object (kicked door, smashed window).
* :func:`cast.anachronism.record_encounter` — addressed NPCs remember an
  out-of-era utterance, tagged by concept.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from cast import scene_log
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
    """Return ``True`` when the occupation names a watcher-type role.

    The match is case-insensitive and substring-based so variants like
    ``"city guard"``, ``"night watchman"``, and ``"Praetorian guard"``
    all qualify. ``None`` and empty occupations return ``False``.
    """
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

    ``delta_text`` is the persistent state change returned by the
    ItemGenerator in interact mode — it already reads as prose
    ("The front shutter hangs splintered and broken."). We prefix it
    with the raw player action so the NPC prompt has both the intent
    ("smash the shutter") and the result ("shutter hangs splintered")
    to react to.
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
    """Build a :class:`WitnessedAggression` for an aggressive NPC INTERACT (KER-33).

    Parallel to :func:`build_object_smash_witness` but for the NPC
    target case: when the player punches or otherwise physically
    attacks a scene NPC, guards standing in the same room need the
    same "someone watched you do this" channel so their mood flips to
    ``"threatened"`` and the NPC-turn prompt sees the incident clause.
    """
    action = (player_action or "").strip() or "attacked"
    description = "{0} attacked {1}.".format(action.rstrip("."), target_name) if target_name else action
    return WitnessedAggression(
        kind=WITNESS_KIND_NPC_ATTACK,
        target=target_name,
        location_id=location_id,
        description=description,
    )


def _eligible_for_bump(npc: object) -> bool:
    """Return ``True`` when ``npc`` is a neutral-mood guard witness.

    Extracted so :func:`bump_guard_moods` stays well under the WPS231
    cognitive-complexity budget — the predicate is purely local to the
    mood-bump decision and has no call sites elsewhere.
    """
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
    """Flip ``current_mood`` to ``new_mood`` for neutral guard witnesses.

    Only NPCs whose current mood is exactly ``"neutral"`` are bumped,
    so an already-hostile or -enraged guard is never de-escalated. The
    occupation filter reuses :func:`is_guard_occupation` so tailors
    and beggars in the same scene are untouched.

    Returns the list of UUIDs that were actually bumped, useful for
    logging or test assertions.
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

    ``KnowledgeScope.LOCAL`` is exactly the source class
    :meth:`KnowledgeQueryEngine.get_memories_held_by` returns, and
    ``subject_id`` is the player's UUID so the memory resolves to them.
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

    Short-circuits when there is nothing to remember (no witnesses or
    empty delta) so a silent "bumping into a wall" INTERACT does not
    spam the graph with ghost memory nodes.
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


def cowitness_uuids(
    targeted_uuids: set[UUID],
    game_state: GameState,
) -> list[UUID]:
    """Return UUIDs of initialised scene NPCs who aren't the dialogue targets.

    A scene NPC counts as a co-witness when its ``uuid`` is set *and*
    the matching ``NPCCard`` is already registered in ``game_state.npcs``
    — that is, :meth:`DialogueHandler.init_scene_npcs` has already run
    on it this turn (or a previous one). Uninitialised ``SceneNPC``
    stubs are skipped: they have no graph node yet, so attaching a
    ``WITNESSED`` edge would dangle.
    """
    scene = game_state.current_scene
    if not scene:
        return []
    return [
        snpc.uuid
        for snpc in scene.npcs_present
        if snpc.uuid is not None and snpc.uuid in game_state.npcs and snpc.uuid not in targeted_uuids
    ]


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

    The text deliberately mentions every targeted NPC *by name* so a
    later ``get_memories_held_by`` query can match on the statement, the
    speaker, or the listener. Co-witness memories bypass the LLM
    summariser entirely — the raw exchange is cheap, deterministic,
    and already contains enough signal for downstream Actor prompts.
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
    """Emit a personal-experience memory for every non-targeted scene NPC.

    Co-witness memories are created via
    :meth:`MemoryManager.create_memory_from_event` with
    ``KnowledgeScope.LOCAL`` so they land as ``PERSONAL_EXPERIENCE``
    nodes — exactly the source class
    :meth:`KnowledgeQueryEngine.get_memories_held_by` returns. No LLM
    calls are issued; the overheard transcript is embedded verbatim so
    a subsequent Actor prompt asking NPC B about the player's
    statement has something concrete to match against.

    When no dialogue was actually produced this turn (``work_items``
    empty — e.g. a TALK plan that resolved to a pure "look around"
    with no targets), we short-circuit: there is nothing for the
    bystanders to overhear and no transcript to store.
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
