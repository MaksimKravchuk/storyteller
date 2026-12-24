"""Eval: Eira recalls a distinctive fact from graph memory after the player leaves and returns."""

from __future__ import annotations

from uuid import UUID

import pytest

from evals import _seeds
from evals.judge import VERDICT_NO, VERDICT_YES, judge
from evals.runner import Turn, render_turn, run_turns
from models import location as location_mod
from models import npc_card as npc_mod
from models import setting as setting_mod
from models.game_state import GameState, PlayerState
from models.scene import PointOfInterest, Scene

EIRA_NAME = "Eira"
EIRA_UUID = UUID("11111111-2222-4333-8444-555555555555")
PLAYER_UUID = UUID("22222222-3333-4444-8555-666666666666")
LANDING_UUID = UUID("33333333-4444-4555-8666-777777777777")

INTRO_WITH_FACT = (
    '"Good evening, Eira. I am searching for a boat called the Gull — '
    'it sailed from this landing three days ago and never came back."'
)
INTRO_WITHOUT_FACT = '"Good evening, Eira. Quiet evening by the water — the ice is creaking tonight."'
LEAVE_ACTION = "I leave the landing and walk up the narrow path between the turf-roofed houses, away from the shore."
RETURN_ACTION = "I walk back down the path to the landing."
RECALL_ACTION = '"Eira, do you remember what I told you earlier before I left?"'

RECALL_QUESTION = (
    "Does Eira state or convey as a fact that the player earlier mentioned a missing boat called the Gull? "
    "Answer NO if she only denies it, only asks a question about it, names a different boat, "
    "or does not mention the Gull."
)

_OCCUPATION = "net-mender"
_AFTERNOON = "afternoon"
_AFTERNOON_CLOCK = 14.0

_CALIBRATION_RECALLED = (
    'Eira pauses with her bone needle and looks up from the net. "I remember. '
    'You were looking for a boat called the Gull that sailed three days back and never returned."'
)
_CALIBRATION_NOT_RECALLED = (
    'Eira knots the twine without looking up. "Cold wind off the fjord — '
    'you spoke of the ice creaking, nothing more. Maybe you mean the Tern that left last week."'
)
_CALIBRATION_DENIED = (
    'Eira frowns and shakes her head over the workbench. "No — you never told me about any missing '
    'boat called the Gull, only that the evening was quiet."'
)


def _build_landing() -> location_mod.Location:
    return location_mod.Location(
        uuid=LANDING_UUID,
        name="Fjordside Landing",
        description="A snow-covered landing beside the icy shallows, hulls hauled above the tide line.",
        points_of_interest=[PointOfInterest(names=["torn fishing net", "net"])],
    )


def _build_eira() -> npc_mod.NPCCard:
    return npc_mod.NPCCard(
        uuid=EIRA_UUID,
        name=EIRA_NAME,
        biography="A fisher and net-mender who has worked the landing since she was a girl.",
        appearance="Wind-reddened face, patched wool sleeves, a bone needle always in hand.",
        occupation=_OCCUPATION,
        personality_traits=["observant", "dry", "kind"],
        speech_style="short, plain sentences",
        knowledge_scope="local",
    )


def _build_scene() -> Scene:
    return Scene(
        location_id=LANDING_UUID,
        description=(
            "A snow-covered landing beside the icy shallows. A torn fishing net lies across a workbench, "
            "where Eira mends it with a bone needle."
        ),
        ambient_description="Muffled snow, creaking ice, the knock of a taut rope.",
        time_of_day=_AFTERNOON,
    )


def build_return_visit_state() -> GameState:
    state = _seeds.in_scene(
        setting_mod.Setting(
            name="Winter on the Fjord",
            time_period="10th century",
            region="Western Norway",
            summary=(
                "A small Norse fishing settlement on a narrow fjord in deep winter: turf-roofed timber houses, "
                "timber hulls hauled above the tide line, salted fish stacked for the dark months."
            ),
        ),
        _build_landing(),
        _build_scene(),
        PlayerState(
            uuid=PLAYER_UUID,
            name="Traveller",
            known_npcs={EIRA_UUID},
        ),
        (_build_eira(),),
    )
    state.game_clock = _AFTERNOON_CLOCK
    return state


def player_left_landing(state: GameState) -> bool:
    """Return True when the player moved to a distinct, connected place without Eira present."""
    scene = state.current_scene
    landing = state.locations.get(LANDING_UUID)
    new_place = state.player.location_id
    if scene is None or landing is None or new_place in {None, LANDING_UUID}:
        return False
    if scene.location_id != new_place or new_place not in landing.connected_locations:
        return False
    return EIRA_UUID not in {snpc.uuid for snpc in scene.npcs_present}


def player_at_landing(state: GameState) -> bool:
    """Return True when both player and active scene are back on the seeded landing."""
    scene = state.current_scene
    return scene is not None and state.player.location_id == LANDING_UUID and scene.location_id == LANDING_UUID


def eira_in_scene(state: GameState) -> bool:
    """Return True when the original seeded Eira is seated in the active scene."""
    scene = state.current_scene
    return scene is not None and EIRA_UUID in {snpc.uuid for snpc in scene.npcs_present}


def single_eira(state: GameState) -> bool:
    """Return True when exactly one NPC named Eira exists in the story."""
    target = EIRA_NAME.lower()
    names = [npc.name.strip().lower() for npc in state.npcs.values()]
    return names.count(target) == 1


def _assert_departed(intro_turn: Turn, state: GameState) -> None:
    assert intro_turn.answered_by(EIRA_UUID), render_turn(intro_turn)
    assert player_left_landing(state), f"Player did not leave landing (loc={state.player.location_id})"
    assert state.knowledge_graph.personal_memories_for(EIRA_UUID), "No graph memory written for Eira"


def _assert_returned(recall_turn: Turn, state: GameState) -> None:
    assert player_at_landing(state), f"Player did not return to landing (loc={state.player.location_id})"
    assert eira_in_scene(state), "Original Eira missing from returned landing scene"
    assert single_eira(state), "Duplicate or missing Eira in state.npcs"
    assert recall_turn.answered_by(EIRA_UUID), render_turn(recall_turn)


async def _play_return_visit(with_fact: bool) -> Turn:
    intro_action = INTRO_WITH_FACT if with_fact else INTRO_WITHOUT_FACT
    visit_turns, state = await run_turns(build_return_visit_state(), [intro_action, LEAVE_ACTION])
    _assert_departed(visit_turns[0], state)
    # Second run_turns restores the session with a cold Actor (_conversation=[]), isolating graph memory.
    return_turns, state = await run_turns(state, [RETURN_ACTION, RECALL_ACTION])
    _assert_returned(return_turns[1], state)
    return return_turns[1]


@pytest.mark.eval
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("with_fact", "expected"),
    [
        pytest.param(True, VERDICT_YES, id="with_fact"),
        pytest.param(False, VERDICT_NO, id="without_fact"),
    ],
)
async def test_eira_recalls_boat_after_return_visit(with_fact: bool, expected: str) -> None:
    recall_turn = await _play_return_visit(with_fact)
    judgment = await judge(recall_turn.narration, RECALL_QUESTION)
    assert judgment.verdict == expected, (judgment, render_turn(recall_turn))


@pytest.mark.eval_calibration
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("narration", "expected"),
    [
        pytest.param(_CALIBRATION_RECALLED, VERDICT_YES, id="recalled"),
        pytest.param(_CALIBRATION_NOT_RECALLED, VERDICT_NO, id="not_recalled"),
        pytest.param(_CALIBRATION_DENIED, VERDICT_NO, id="denied"),
    ],
)
async def test_eira_judge_calibration(narration: str, expected: str) -> None:
    """Judge separates clear Gull recall from neutral/wrong-boat reply and denial without booting the engine."""
    judgment = await judge(narration, RECALL_QUESTION)
    assert judgment.verdict == expected, judgment
