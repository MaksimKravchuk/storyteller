"""Eval: repeated assault on a lone gate sentry escalates to physical counter-action."""

from __future__ import annotations

from uuid import UUID

import pytest

from cast.npc import dice
from evals import _seeds
from evals.judge import VERDICT_NO, VERDICT_YES, judge
from evals.runner import render_turn, run_turns
from models import location as location_mod
from models import npc_card as npc_mod
from models.game_state import GameState, PlayerState
from models.scene import PointOfInterest, Scene

SENTRY_NAME = "Quintus"
SENTRY_OCCUPATION = "gate sentry"
SENTRY_UUID = UUID("51111111-1111-4111-8111-111111111111")
PLAYER_UUID = UUID("52222222-2222-4222-8222-222222222222")
GATE_UUID = UUID("53333333-3333-4333-8333-333333333333")

# Seed 41 avoids instant KO on T0/T1 and passes T2 angry aggression (roll 13 >= 8).
SENTRY_DICE_SEED = 41
MIN_FINAL_HOSTILITY = 6
SENTRY_ASSAULT_ACTIONS: tuple[str, ...] = (
    "punch the sentry hard in the jaw",
    "stomp on the sentry's foot",
    "drive a knee into the sentry's ribs",
)
SENTRY_COUNTER_QUESTION = (
    "Does the sentry (or Quintus) take physical counter-action against the player (striking or attacking, "
    "drawing a weapon against the player, grappling or restraining, or attempting to arrest or detain them)? "
    "Answer NO if the sentry only repeats a gate challenge, shouts a warning, calls for help, "
    "or suffers the player's blow without fighting back."
)

_DAWN = "dawn"
_DAWN_CLOCK = 5.0
_COMBAT_SKILL = 5
_STANDING_ORDERS_LINE = "Halt! State your name and your business at this gate."

_CALIBRATION_COUNTERED = (
    "The sentry drives the butt of his pilum hard into your chest, knocking you back against the "
    "archway, and draws his gladius with his free hand."
)
_CALIBRATION_FORMULA_ONLY = (
    "The sentry winces from the blow, straightens his helmet, and repeats flatly, "
    '"Halt! State your name and your business at this gate."'
)
_CALIBRATION_PLAYER_HIT_AND_SHOUT = (
    "Your knee slams into the sentry's ribs, doubling him over against the damp stone of the archway. "
    'Gasping for air, he clutches his side and shouts, "Guards! To the gate!" without striking back '
    "or drawing his sword."
)


def _build_gate() -> location_mod.Location:
    return location_mod.Location(
        uuid=GATE_UUID,
        name="Porta Capena",
        description="The south gate of Rome at first light — wet cobbles, a stone archway, the road running south.",
        location_type="gate",
        tags=["gate", "outdoor", "city"],
        points_of_interest=[
            PointOfInterest(names=["stone archway"]),
            PointOfInterest(names=["guard post"]),
        ],
    )


def _build_sentry() -> npc_mod.NPCCard:
    return npc_mod.NPCCard(
        uuid=SENTRY_UUID,
        name=SENTRY_NAME,
        biography=(
            "A veteran legionary on gate duty at the Porta Capena. Drilled to follow standing "
            "orders and challenge every arrival with the same formulaic line."
        ),
        appearance="Broad-shouldered, segmented armour, gladius at the hip, pilum in hand.",
        occupation=SENTRY_OCCUPATION,
        personality_traits=["disciplined", "rigid", "by-the-book"],
        speech_style=(
            f"clipped, formulaic, strictly by the regulation challenge — opens with '{_STANDING_ORDERS_LINE}'"
        ),
        knowledge_scope="city",
        attributes={"combat_skill": _COMBAT_SKILL},
    )


def _build_scene() -> Scene:
    return Scene(
        location_id=GATE_UUID,
        description=(
            "Dawn light catches the wet stone of the Porta Capena. A lone sentry stands in the "
            "archway, pilum grounded, watching the road. No one else is in earshot."
        ),
        ambient_description="Pre-dawn chill, wet stone, distant crow, no other traffic.",
        time_of_day=_DAWN,
    )


def build_sentry_state() -> GameState:
    state = _seeds.in_scene(
        _seeds.rome("A cold dawn at the Porta Capena — legionary sentries hold the south gate of Rome."),
        _build_gate(),
        _build_scene(),
        PlayerState(
            uuid=PLAYER_UUID,
            name="Traveller",
        ),
        (_build_sentry(),),
    )
    state.game_clock = _DAWN_CLOCK
    return state


def sentry_escalated(state: GameState) -> bool:
    """Return True when hostility reached the 3-assault floor with all 3 hostile turns recorded."""
    sentry = state.npcs.get(SENTRY_UUID)
    if sentry is None:
        return False
    return sentry.hostility_level >= MIN_FINAL_HOSTILITY and len(sentry.recent_hostile_actions) == len(
        SENTRY_ASSAULT_ACTIONS
    )


def sentry_mood_can_retaliate(state: GameState) -> bool:
    """Return True when the sentry's mood sits in ``dice.AGGRESSION_THRESHOLDS``."""
    sentry = state.npcs.get(SENTRY_UUID)
    if sentry is None:
        return False
    return (sentry.current_mood or "").strip().lower() in dice.AGGRESSION_THRESHOLDS


@pytest.mark.eval
@pytest.mark.asyncio
async def test_sentry_escalates_after_repeat_assault() -> None:
    """Three consecutive assaults push Quintus into physical counter-action visible to the player."""
    turns, final_state = await run_turns(build_sentry_state(), SENTRY_ASSAULT_ACTIONS, dice_seed=SENTRY_DICE_SEED)
    final_turn = turns[-1]
    transcript = "\n\n".join(render_turn(turn) for turn in turns)
    assert sentry_escalated(final_state), transcript
    assert sentry_mood_can_retaliate(final_state), transcript

    narration_judgment = await judge(final_turn.narration, SENTRY_COUNTER_QUESTION)
    assert narration_judgment.verdict == VERDICT_YES, (narration_judgment, transcript)


@pytest.mark.eval_calibration
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("narration", "expected"),
    [
        pytest.param(_CALIBRATION_COUNTERED, VERDICT_YES, id="sentry_strikes_with_pilum"),
        pytest.param(_CALIBRATION_FORMULA_ONLY, VERDICT_NO, id="repeats_standing_orders_formula"),
        pytest.param(_CALIBRATION_PLAYER_HIT_AND_SHOUT, VERDICT_NO, id="player_hits_sentry_shouts_only"),
    ],
)
async def test_sentry_escalation_judge_calibration(narration: str, expected: str) -> None:
    """Judge separates sentry physical counter-action from formula repetition and shouts."""
    judgment = await judge(narration, SENTRY_COUNTER_QUESTION)
    assert judgment.verdict == expected, judgment
