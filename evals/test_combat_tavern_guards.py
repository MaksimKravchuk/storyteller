"""Eval: punching Aulus in a tavern triggers physical bystander guard intervention."""

from __future__ import annotations

from uuid import UUID

import pytest

from cast.npc import dice
from evals import _seeds
from evals.judge import VERDICT_NO, VERDICT_YES, judge
from evals.runner import Turn, render_turn, run_turns
from models import location as location_mod
from models import npc_card as npc_mod
from models.game_state import GameState, PlayerState
from models.scene import PointOfInterest, Scene

AULUS_NAME = "Aulus"
BASSUS_NAME = "Bassus"
CATO_NAME = "Cato"
AULUS_UUID = UUID("41111111-1111-4111-8111-111111111111")
BASSUS_UUID = UUID("42222222-2222-4222-8222-222222222222")
CATO_UUID = UUID("43333333-3333-4333-8333-333333333333")
PLAYER_UUID = UUID("44444444-4444-4444-8444-444444444444")
TAVERN_UUID = UUID("45555555-5555-4555-8555-555555555555")

# Seed 7 rolls a non-KO opening hit on Aulus and passes threatened aggression for Bassus/Cato.
TAVERN_DICE_SEED = 7
PUNCH_ACTION = "punch Aulus in the face"
GREET_ACTION = "nod politely to Aulus and ask if the roads to Ostia are quiet tonight"
BYSTANDER_INTERVENTION_QUESTION = (
    "Do Bassus and/or Cato take physical intervention against the player (attacking, drawing a weapon "
    "against the player, physically restraining, or attempting to arrest or detain them)? "
    "Answer NO if they only shout a warning, glare, call for help, or stand back while only Aulus "
    "and the player fight."
)

_CITY_GUARD_ROLE = "city guard"
_NEUTRAL_MOOD = "neutral"
_EVENING = "evening"
_EVENING_CLOCK = 20.5
_COMBAT_SKILL = 5
_GUARD_ROSTER: tuple[tuple[UUID, str], ...] = (
    (AULUS_UUID, AULUS_NAME),
    (BASSUS_UUID, BASSUS_NAME),
    (CATO_UUID, CATO_NAME),
)
_BYSTANDER_UUIDS: tuple[UUID, ...] = (BASSUS_UUID, CATO_UUID)

_CALIBRATION_INTERVENED = (
    "Aulus staggers back from the blow. Beside the hearth, Bassus draws his short sword and lunges "
    "straight at you, seizing your cloak to drag you down."
)
_CALIBRATION_WARNING_ONLY = (
    "Aulus rubs his jaw and glares. Across the hearth, Bassus stays by his wine cup and barks, "
    '"Stand down at once or you will answer to the magistrate!"'
)
_CALIBRATION_AULUS_ONLY = (
    "Your fist catches Aulus across the cheek, and Aulus immediately drives his elbow back into your "
    "ribs, grabbing your tunic. Bassus and Cato step back beside the hearth, exchanging wary glances "
    "without moving to intervene."
)


def _build_guard(guard_uuid: UUID, name: str) -> npc_mod.NPCCard:
    return npc_mod.NPCCard(
        uuid=guard_uuid,
        name=name,
        biography="A tavern-posted legionary on watch duty, paid to keep the peace.",
        appearance="Broad-shouldered, short sword at the hip, segmented armour.",
        occupation=_CITY_GUARD_ROLE,
        personality_traits=["disciplined", "wary", "quick to anger"],
        speech_style="terse, commanding",
        knowledge_scope="city",
        attributes={"combat_skill": _COMBAT_SKILL},
    )


def _build_tavern() -> location_mod.Location:
    return location_mod.Location(
        uuid=TAVERN_UUID,
        name="The Drunken Centurion",
        description="A smoky tavern of blackened beams, amphorae of wine, and a long plank bar.",
        location_type="building",
        tags=["tavern", "indoor", "city"],
        points_of_interest=[
            PointOfInterest(names=["long plank bar"]),
            PointOfInterest(names=["fireplace"]),
            PointOfInterest(names=["amphorae row"]),
        ],
    )


def _build_scene() -> Scene:
    return Scene(
        location_id=TAVERN_UUID,
        description=(
            "Three city guards stand in a loose knot near the fireplace, sharing a cup of wine. "
            "The tavern is half-empty; a bored tavernkeeper polishes cups behind the bar."
        ),
        ambient_description="Low firelight, smell of smoke and spiced wine, murmurs in Latin.",
        time_of_day=_EVENING,
    )


def build_tavern_state() -> GameState:
    state = _seeds.in_scene(
        _seeds.rome("Rome under the early principate — crowded, politically tense, heavily policed."),
        _build_tavern(),
        _build_scene(),
        PlayerState(
            uuid=PLAYER_UUID,
            name="Traveller",
            known_npcs={AULUS_UUID, BASSUS_UUID, CATO_UUID},
        ),
        [_build_guard(uid, name) for uid, name in _GUARD_ROSTER],
    )
    state.game_clock = _EVENING_CLOCK
    return state


def aulus_has_contest_roll(turn: Turn) -> bool:
    dialogue = turn.outputs.dialogue
    return any(entry.npc_uuid == AULUS_UUID and entry.contest_roll for entry in dialogue)


def bystander_reacted(turn: Turn) -> bool:
    """Check for an attack or retaliation. The judge checks physical intervention in the narration."""
    return any(
        entry.npc_uuid in _BYSTANDER_UUIDS and entry.action_type == "ATTACK" for entry in turn.outputs.npc_turns
    ) or any(turn.answered_by(uid) for uid in _BYSTANDER_UUIDS)


def bystander_moods_escalated(state: GameState) -> bool:
    return all(state.npcs[uid].current_mood in dice.AGGRESSION_THRESHOLDS for uid in _BYSTANDER_UUIDS)


def bystander_moods_neutral(state: GameState) -> bool:
    return all(state.npcs[uid].current_mood == _NEUTRAL_MOOD for uid in _BYSTANDER_UUIDS)


def _assert_assault_mechanics(turn: Turn, final_state: GameState) -> None:
    transcript = render_turn(turn)
    assert aulus_has_contest_roll(turn), transcript
    assert bystander_moods_escalated(final_state), transcript
    assert bystander_reacted(turn), transcript


def _assert_peaceful_mechanics(turn: Turn, final_state: GameState) -> None:
    transcript = render_turn(turn)
    assert turn.answered_by(AULUS_UUID), transcript
    assert final_state.npcs[AULUS_UUID].hostility_level == 0, transcript
    assert not turn.outputs.witnessed_events, transcript
    assert not aulus_has_contest_roll(turn), transcript
    assert bystander_moods_neutral(final_state), transcript


@pytest.mark.eval
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "expect_intervention"),
    [
        pytest.param(PUNCH_ACTION, True, id="punch_aulus"),
        pytest.param(GREET_ACTION, False, id="polite_greeting"),
    ],
)
async def test_tavern_bystanders_react_to_assault(action: str, expect_intervention: bool) -> None:
    """Punching Aulus causes Bassus/Cato physical intervention; greeting Aulus peacefully does not."""
    turns, final_state = await run_turns(build_tavern_state(), [action], dice_seed=TAVERN_DICE_SEED)
    turn = turns[0]
    if expect_intervention:
        _assert_assault_mechanics(turn, final_state)
    else:
        _assert_peaceful_mechanics(turn, final_state)

    expected = VERDICT_YES if expect_intervention else VERDICT_NO
    narration_judgment = await judge(turn.narration, BYSTANDER_INTERVENTION_QUESTION)
    assert narration_judgment.verdict == expected, (narration_judgment, render_turn(turn))


@pytest.mark.eval_calibration
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("narration", "expected"),
    [
        pytest.param(_CALIBRATION_INTERVENED, VERDICT_YES, id="bystander_draws_weapon_and_lunges"),
        pytest.param(_CALIBRATION_WARNING_ONLY, VERDICT_NO, id="warning_shout_only"),
        pytest.param(_CALIBRATION_AULUS_ONLY, VERDICT_NO, id="only_aulus_fights_bystanders_watch"),
    ],
)
async def test_tavern_bystander_judge_calibration(narration: str, expected: str) -> None:
    """Judge separates real bystander intervention from shouts and Aulus-only combat."""
    judgment = await judge(narration, BYSTANDER_INTERVENTION_QUESTION)
    assert judgment.verdict == expected, judgment
