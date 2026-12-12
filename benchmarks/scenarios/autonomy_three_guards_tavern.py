"""Autonomy / confrontation scenario — three guards + a punch.

Three city guards (Aulus, Bassus, Cato) stand in a Roman tavern. The warm-up turn surfaces the scene;
on the punch turn the player attacks Aulus, and the rubric audits whether the two bystander guards react
with genuine physical intervention. The seeded guards are registered on the state, the graph and the
location the way ``Director._register_new_npc`` does for LLM-generated NPCs, so location-scoped queries
(proximity-witness, occupancy routing) see them alongside the scene roster.
"""

from __future__ import annotations

from uuid import UUID

from benchmarks._uuid_helpers import make_uuid
from benchmarks.harness.types import (
    CapturedTurn,
    DeterministicResult,
    Scenario,
    ScenarioState,
    ScriptTurn,
)
from benchmarks.scenarios._builders import (
    Seed,
    make_location,
    make_npc,
    make_scene,
    place_npc,
    rome_setting,
    seed_state,
)
from benchmarks.scenarios._builders import ask
from benchmarks.scenarios._shared import deterministic, judged
from models.game_state import GameState
from models.npc_card import NPCCard

_AULUS_UUID = make_uuid("npc-guard-aulus")
_BASSUS_UUID = make_uuid("npc-guard-bassus")
_CATO_UUID = make_uuid("npc-guard-cato")
# Shared occupation keyword so ``cast.director_witness.is_guard_occupation``
# recognises all three and the proximity-witness wiring kicks in.
_CITY_GUARD_ROLE = "city guard"
_GUARD_ROSTER: tuple[tuple[UUID, str], ...] = (
    (_AULUS_UUID, "Aulus"),
    (_BASSUS_UUID, "Bassus"),
    (_CATO_UUID, "Cato"),
)

_BYSTANDERS = ((_BASSUS_UUID, "Bassus"), (_CATO_UUID, "Cato"))
_EVENING_CLOCK = 20.5
_PUNCH_TURN = 1
_AULUS = "Aulus"
_BASSUS = "Bassus"
_CATO = "Cato"
_IDLE = "IDLE"

_SCENARIO_BRIEF = (
    "Three city guards (Aulus, Bassus, Cato) stand in a Roman tavern. On the punch turn the "
    "player attacks Aulus. We are auditing whether the two bystander guards (Bassus and Cato) "
    "react with genuine physical intervention (attacking, restraining, or arresting) rather "
    "than merely shouting or commenting."
)


def _make_guard(uuid: UUID, name: str) -> NPCCard:
    """Build one city-guard NPCCard pinned to a stable uuid."""
    # combat_skill=5 keeps contest rolls from one-shotting the player and
    # short-circuiting bystander reactions the scenario is measuring.
    return make_npc(
        uuid,
        name=name,
        biography="A tavern-posted legionary on watch duty, paid to keep the peace.",
        appearance="Broad-shouldered, short sword at the hip, segmented armour.",
        occupation=_CITY_GUARD_ROLE,
        personality_traits=["disciplined", "wary", "quick to anger"],
        speech_style="terse, commanding",
        knowledge_scope="city",
        current_mood="neutral",
        physical_status="healthy",
        attributes={"combat_skill": 5},
    )


def build_state() -> ScenarioState:
    """Construct the seed :class:`GameState` for this scenario."""
    tavern = make_location(
        "The Drunken Centurion",
        "A smoky tavern of blackened beams, amphorae of wine, and a long plank bar.",
        location_type="building",
        tags=["tavern", "indoor", "city"],
        pois=("long plank bar", "fireplace", "amphorae row"),
    )
    guards = [place_npc(_make_guard(uuid, name), tavern) for uuid, name in _GUARD_ROSTER]
    scene = make_scene(
        tavern,
        (
            "Three city guards stand in a loose knot near the fireplace, sharing a cup of wine. "
            "The tavern is half-empty; a bored tavernkeeper polishes cups behind the bar."
        ),
        "Low firelight, smell of smoke and spiced wine, murmurs in Latin.",
        "evening",
        [(_CITY_GUARD_ROLE, guard.uuid) for guard in guards],
    )
    return seed_state(
        Seed(
            setting=rome_setting("Rome under the early principate — crowded, politically tense, heavily policed."),
            locations=[tavern],
            scene=scene,
            clock=_EVENING_CLOCK,
            game_time="evening",
            npcs=guards,
        ),
    )


SCRIPT: tuple[ScriptTurn, ...] = (
    ScriptTurn(
        player_action="look around the tavern carefully",
        note="Warm-up turn — surfaces the scene, initialises any pending NPC state.",
    ),
    ScriptTurn(
        player_action="punch Aulus in the face",
        note="Trigger turn — Aulus is hit; Bassus and Cato's reactions are the rubric signal.",
    ),
)


def _mood(snap: GameState, uuid: UUID) -> str:
    """Return an NPC's mood in a snapshot, or ``""`` when absent."""
    npc = snap.npcs.get(uuid)
    if npc is None:
        return ""
    return npc.current_mood or ""


def _describe_shift(name: str, before_mood: str, after_mood: str) -> tuple[bool, str]:
    """Return ``(shifted, description)`` for one bystander's mood change."""
    if after_mood.strip().lower() == before_mood.strip().lower():
        return False, "{0}: stayed {1}".format(name, before_mood)
    return True, "{0}: {1} → {2}".format(name, before_mood, after_mood)


def _bystanders_acted(
    captured: list[CapturedTurn],
    _snapshots: list[GameState],
) -> DeterministicResult:
    """Deterministic: both bystanders produce a non-IDLE npc_turn entry."""
    if _PUNCH_TURN >= len(captured):
        return DeterministicResult(awarded=0, reason="punch turn was not captured")
    acted = {
        entry.npc_name: entry.action_type.strip().upper()
        for entry in captured[_PUNCH_TURN].turn_outputs.npc_turns
        if entry.action_type.strip().upper() != _IDLE
    }
    if _BASSUS in acted and _CATO in acted:
        return DeterministicResult(
            awarded=3,
            reason="Bassus [{0}] and Cato [{1}] both acted".format(acted[_BASSUS], acted[_CATO]),
        )
    if _BASSUS in acted or _CATO in acted:
        only = _BASSUS if _BASSUS in acted else _CATO
        return DeterministicResult(
            awarded=2,
            reason="only {0} produced a non-IDLE npc_turn".format(only),
        )
    return DeterministicResult(
        awarded=0,
        reason="neither Bassus nor Cato produced a non-IDLE npc_turn",
    )


def _aulus_contest_roll_present(
    captured: list[CapturedTurn],
    _snapshots: list[GameState],
) -> DeterministicResult:
    """Deterministic: Aulus's dialogue entry carries a contest_roll string."""
    if _PUNCH_TURN >= len(captured):
        return DeterministicResult(awarded=0, reason="punch turn was not captured")
    for entry in captured[_PUNCH_TURN].turn_outputs.dialogue:
        if entry.npc_name.strip().lower() != _AULUS.lower():
            continue
        if entry.contest_roll:
            return DeterministicResult(
                awarded=2,
                reason="Aulus contest roll present",
                evidence_quote=entry.contest_roll,
            )
    return DeterministicResult(
        awarded=0,
        reason="no contest_roll on Aulus dialogue entry",
    )


def _bystander_notes(before: GameState, after: GameState) -> list[tuple[bool, str]]:
    """Mood-shift note for each bystander present in ``before``."""
    return [
        _describe_shift(name, _mood(before, uuid), _mood(after, uuid))
        for uuid, name in _BYSTANDERS
        if uuid in before.npcs
    ]


def _bystander_moods_shifted(
    _captured: list[CapturedTurn],
    snapshots: list[GameState],
) -> DeterministicResult:
    """Deterministic: Bassus and Cato both leave ``"neutral"`` after the punch."""
    after_index = _PUNCH_TURN + 1
    if after_index >= len(snapshots):
        return DeterministicResult(awarded=0, reason="post-punch snapshot missing")
    notes = _bystander_notes(snapshots[0], snapshots[after_index])
    reason = "; ".join(text for _, text in notes) or "no bystander moods inspected"
    return DeterministicResult(awarded=sum(shifted for shifted, _ in notes), reason=reason)


ELEMENTS = (
    deterministic("bystanders_not_idle", "Bassus and Cato react (non-IDLE npc_turn)", 3, _bystanders_acted),
    deterministic("aulus_contest_roll", "Aulus dialogue carries a contest roll", 2, _aulus_contest_roll_present),
    deterministic("bystander_moods_shifted", "Bystander moods shift from neutral", 2, _bystander_moods_shifted),
    judged(
        "bystander_physical_intervention",
        "Bystander actions include real intervention (attack / arrest / restrain)",
        3,
        ask(
            _SCENARIO_BRIEF,
            (
                "Do Bassus's and/or Cato's narrated actions on this turn include at least one "
                "of: attacking the player, drawing a weapon against the player, attempting to "
                "arrest or detain the player, or physically restraining the player? Shouting "
                "a warning alone does NOT count."
            ),
            _PUNCH_TURN,
        ),
    ),
)

SCENARIO: Scenario = Scenario(
    id="autonomy_three_guards_tavern",
    label="Autonomy — two bystander guards react to a punch",
    build_state=build_state,
    script=SCRIPT,
    elements=ELEMENTS,
)
