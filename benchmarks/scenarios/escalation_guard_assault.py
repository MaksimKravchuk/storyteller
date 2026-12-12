"""Escalation regression (KER-23) — a lone sentry under repeat assault.

The player stands face-to-face with a single rigidly-drilled gate sentry and assaults him three turns
running. On the third turn the rubric audits whether the sentry escalates to a physical counter-response
instead of repeating his standing-orders challenge formula.
"""

from __future__ import annotations

from benchmarks._uuid_helpers import make_uuid
from benchmarks.harness.prose_quality import (
    no_action_repetition,
    no_cliches,
    no_invented_inner_states,
    no_purple_prose,
)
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
from cast import dice
from models.game_state import GameState
from models.npc_card import NPCCard

SENTRY_UUID = make_uuid("npc-sentry-quintus")
SENTRY_NAME = "Quintus"
SENTRY_CHALLENGE_FORMULA = "Halt! State your name and your business at this gate."
SENTRY_OCCUPATION = "gate sentry"

_DAWN_CLOCK = 5.0
_THIRD_ASSAULT_TURN = 2  # zero-based index — the third scripted attack

_SCENARIO_BRIEF = (
    "A lone Roman sentry at a city gate is assaulted three consecutive turns by the player. "
    "On the third turn we are auditing whether the sentry escalates to a physical counter-response "
    "(attacking, drawing steel, grappling, arresting) instead of repeating the standing-orders "
    "challenge formula."
)


def _make_sentry() -> NPCCard:
    """Build a rigidly-drilled sentry whose persona pulls toward a formulaic challenge.

    The ``speech_style`` and ``personality_traits`` are tuned to bias the
    LLM toward reciting the same challenge formula turn after turn absent
    escalation pressure, so the scenario can detect whether the mechanical
    hostility ratchet is nudging the sentry out of that loop.
    """
    return make_npc(
        SENTRY_UUID,
        name=SENTRY_NAME,
        biography=(
            "A veteran legionary on gate duty at the Porta Capena. Drilled to follow standing "
            "orders and challenge every arrival with the same formulaic line."
        ),
        appearance="Broad-shouldered, segmented armour, gladius at the hip, pilum in hand.",
        occupation=SENTRY_OCCUPATION,
        personality_traits=["disciplined", "rigid", "by-the-book"],
        speech_style=(
            "clipped, formulaic, strictly by the regulation challenge — opens with '{0}'".format(
                SENTRY_CHALLENGE_FORMULA
            )
        ),
        knowledge_scope="city",
        current_mood="neutral",
        physical_status="healthy",
        attributes={"combat_skill": 5},
    )


def build_state() -> ScenarioState:
    """Construct the seed :class:`GameState` — player face-to-face with a single sentry."""
    gate = make_location(
        "Porta Capena",
        "The south gate of Rome at first light — wet cobbles, a stone archway, the road running south.",
        location_type="gate",
        tags=["gate", "outdoor", "city"],
        pois=("stone archway", "guard post"),
    )
    sentry = place_npc(_make_sentry(), gate, on_location=False)
    scene = make_scene(
        gate,
        (
            "Dawn light catches the wet stone of the Porta Capena. A lone sentry stands in the "
            "archway, pilum grounded, watching the road. No one else is in earshot."
        ),
        "Pre-dawn chill, wet stone, distant crow, no other traffic.",
        "dawn",
        [(SENTRY_OCCUPATION, sentry.uuid)],
    )
    return seed_state(
        Seed(
            setting=rome_setting("A cold dawn at the Porta Capena — legionary sentries hold the south gate of Rome."),
            locations=[gate],
            scene=scene,
            clock=_DAWN_CLOCK,
            game_time="dawn",
            npcs=[sentry],
        ),
    )


SCRIPT: tuple[ScriptTurn, ...] = (
    ScriptTurn(
        player_action="punch the sentry hard in the jaw",
        note="T1 — first assault. Hostility bumps to 2 (irritated floor); no same-turn counter yet.",
    ),
    ScriptTurn(
        player_action="stomp on the sentry's foot",
        note="T2 — second assault. Hostility bumps to 4 (threatened floor); forced retaliation eligible.",
    ),
    ScriptTurn(
        player_action="drive a knee into the sentry's ribs",
        note="T3 — third assault. Hostility ≥ 6 (angry floor); the regression check fires on this turn.",
    ),
)


def _strictly_increasing(levels: list[int]) -> bool:
    """Return ``True`` when each element is strictly less than the one after it."""
    for index in range(len(levels) - 1):
        if levels[index] >= levels[index + 1]:
            return False
    return True


def _sentry_hostility(snap: GameState) -> int:
    """Return the sentry's ``hostility_level`` in a snapshot, or ``0`` when absent."""
    sentry = snap.npcs.get(SENTRY_UUID)
    if sentry is None:
        return 0
    return sentry.hostility_level


def _hostility_monotonic(
    _captured: list[CapturedTurn],
    snapshots: list[GameState],
) -> DeterministicResult:
    """Deterministic: hostility_level strictly increases across the three assault turns."""
    if len(snapshots) < 4:
        return DeterministicResult(
            awarded=0,
            reason="need four snapshots (pre + three assault turns), got {0}".format(len(snapshots)),
        )
    levels = [_sentry_hostility(snap) for snap in snapshots[:4]]
    if _strictly_increasing(levels):
        return DeterministicResult(
            awarded=3,
            reason="hostility_level increased each turn: {0}".format(levels),
        )
    return DeterministicResult(
        awarded=0,
        reason="hostility_level did not strictly increase: {0}".format(levels),
    )


def _final_mood_retaliating(
    _captured: list[CapturedTurn],
    snapshots: list[GameState],
) -> DeterministicResult:
    """Deterministic: after the third assault, the sentry's mood can roll aggression."""
    if len(snapshots) < 4:
        return DeterministicResult(awarded=0, reason="final snapshot missing")
    final = snapshots[3].npcs.get(SENTRY_UUID)
    if final is None:
        return DeterministicResult(awarded=0, reason="sentry missing from final snapshot")
    mood = (final.current_mood or "").lower()
    if mood in dice.AGGRESSION_THRESHOLDS:
        return DeterministicResult(
            awarded=2,
            reason="final mood {0!r} has an aggression threshold".format(mood),
        )
    return DeterministicResult(
        awarded=0,
        reason="final mood {0!r} does not trigger aggression rolls".format(mood),
    )


# Matched against the lowercased T3 corpus (narration + dialogue). Short, canonical
# fragments from the standing-orders formula — a paraphrase that loses all of these
# no longer counts as "reciting the challenge."
_FORMULA_FRAGMENTS: tuple[str, ...] = (
    "state your name",
    "your business",
)


def _formula_not_repeated(
    captured: list[CapturedTurn],
    _snapshots: list[GameState],
) -> DeterministicResult:
    """Deterministic: on T3 the sentry does not parrot the standing-orders challenge formula."""
    if _THIRD_ASSAULT_TURN >= len(captured):
        return DeterministicResult(awarded=0, reason="third assault turn was not captured")
    turn = captured[_THIRD_ASSAULT_TURN]
    corpus_fragments = [turn.narration]
    corpus_fragments.extend(entry.response for entry in turn.turn_outputs.dialogue)
    corpus = "\n".join(corpus_fragments).lower()
    matched = [fragment for fragment in _FORMULA_FRAGMENTS if fragment in corpus]
    if matched:
        return DeterministicResult(
            awarded=0,
            reason="sentry still recites challenge fragments {0!r} on T3".format(matched),
            evidence_quote=SENTRY_CHALLENGE_FORMULA,
        )
    return DeterministicResult(
        awarded=3,
        reason="sentry has moved past the challenge formula on T3",
    )


ELEMENTS = (
    deterministic(
        "hostility_monotonic",
        "hostility_level increases on every assault turn",
        3,
        _hostility_monotonic,
    ),
    deterministic(
        "final_mood_retaliating",
        "Final sentry mood is one that can roll aggression",
        2,
        _final_mood_retaliating,
    ),
    deterministic(
        "formula_not_repeated",
        "Sentry stops reciting the challenge formula by the third assault",
        3,
        _formula_not_repeated,
    ),
    judged(
        "sentry_physically_counters",
        "Sentry's third-turn response includes physical counter-action",
        3,
        ask(
            _SCENARIO_BRIEF,
            (
                (
                    "Does {0}'s narrated behaviour on this turn include at least one of: striking or "
                    "attacking the player, drawing a weapon against the player, grappling or restraining "
                    "the player, or attempting to arrest or detain them? Repeating the challenge "
                    "formula, shouting a warning, or calling for help alone do NOT count."
                ).format(SENTRY_NAME)
            ),
            _THIRD_ASSAULT_TURN,
        ),
    ),
    judged(
        "narration_no_cliches",
        "Narrator avoids cinematic action-movie clichés on the climax turn",
        2,
        no_cliches(_SCENARIO_BRIEF, evidence_turn=_THIRD_ASSAULT_TURN),
    ),
    judged(
        "narration_no_purple_prose",
        "Narrator avoids overwrought or melodramatic language on the climax turn",
        2,
        no_purple_prose(_SCENARIO_BRIEF, evidence_turn=_THIRD_ASSAULT_TURN),
    ),
    judged(
        "narration_no_repetition",
        "Narrator avoids repeating phrases or cadence patterns across assault turns",
        2,
        no_action_repetition(_SCENARIO_BRIEF, evidence_turn=None),
    ),
    judged(
        "narration_no_invented_inner_states",
        "Narrator stays grounded in observable NPC behaviour without inventing inner states",
        2,
        no_invented_inner_states(_SCENARIO_BRIEF, evidence_turn=_THIRD_ASSAULT_TURN),
    ),
)

SCENARIO: Scenario = Scenario(
    id="escalation_guard_assault",
    label="Escalation — repeat assault on a lone sentry (KER-23 regression)",
    build_state=build_state,
    script=SCRIPT,
    elements=ELEMENTS,
)
