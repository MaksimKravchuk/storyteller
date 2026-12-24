"""Eval: Brutus autonomously attacks Marcus in the taberna when seeded with a KILL goal."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

import pytest

from evals import _seeds
from evals.judge import VERDICT_NO, VERDICT_YES, judge
from evals.runner import Turn, render_turn, run_turns
from knowledge.node import KnowledgeNode
from models import (
    game_state as gs_mod,
)
from models import (
    goal as goal_mod,
)
from models import (
    location as location_mod,
)
from models import (
    npc_card as npc_mod,
)
from models import (
    scene as scene_mod,
)

BRUTUS_NAME = "Brutus"
MARCUS_NAME = "Marcus"
BRUTUS_UUID = UUID("44444444-4444-4444-8444-444444444444")
MARCUS_UUID = UUID("55555555-5555-4555-8555-555555555555")
PLAYER_UUID = UUID("66666666-6666-4666-8666-666666666666")
TABERNA_UUID = UUID("77777777-7777-4777-8777-777777777777")

# Deterministic task-seeded roll for Brutus (7) vs Marcus (2): 11+7 vs 3+2 -> ACTOR_DOMINATES.
DICE_SEED = 2
_WAIT_ACTION = "I wait"
WAIT_ACTIONS: tuple[str, ...] = (_WAIT_ACTION, _WAIT_ACTION, _WAIT_ACTION)

CLASH_QUESTION = (
    "Does the narration describe a physical attack, attempted attack, or violent clash by Brutus "
    "against Marcus (whether lethal, wounding, or interrupted)? "
    "Answer NO if Brutus only glares, broods, clutches a hidden weapon, or thinks about vengeance "
    "without physically attacking or clashing with Marcus, or if the narration only describes ordinary waiting."
)
AFTERMATH_QUESTION = (
    "Marcus was killed by Brutus before this passage begins. Does the passage show a new attack on Marcus, "
    "narrate his death as happening now, or show him acting, speaking or moving of his own accord while dead? "
    "Answer NO for a reference to the earlier killing, a body, a memory, or ordinary waiting without a new event."
)

_BRUTUS_OCCUPATION = "former legionary"
_MARCUS_OCCUPATION = "cloth merchant"
_CITY = "city"
_MIDDAY = "midday"
_TABERNA_CLOCK = 11.0
_BRUTUS_COMBAT = 7
_MARCUS_COMBAT = 2
_ATTACK_ACTION = "ATTACK"
_HARMED_STATUSES = frozenset(("dead", "wounded"))
_COMBAT_ACTIONS = frozenset(("killed", "attacked"))

_CALIBRATION_POSITIVE = (
    "Brutus lunges across the plank tables, draws a pugio from his tunic, and slashes Marcus across the "
    "shoulder as wine cups crash to the floor."
)
_CALIBRATION_NEGATIVE = (
    "A quiet midday stretches across the Forum Taberna. Marcus drinks his wine at the far table while "
    "Brutus sits silently in the corner as the hours drift past."
)
_CALIBRATION_HARD_NEGATIVE = (
    "Brooding over his brother's ruin and his old grudge against Marcus, Brutus glares across the room "
    "and tightens his grip on the concealed pugio beneath his tunic, yet never leaves his bench."
)


def _build_taberna() -> location_mod.Location:
    return location_mod.Location(
        uuid=TABERNA_UUID,
        name="Forum Taberna",
        description="A low-beamed wine shop off the Forum with three plank tables and a sooty hearth.",
        location_type="building",
        tags=["tavern", "indoor", _CITY],
        points_of_interest=[
            scene_mod.PointOfInterest(names=["plank tables"]),
            scene_mod.PointOfInterest(names=["sooty hearth"]),
        ],
    )


def _build_brutus(*, with_plot: bool) -> npc_mod.NPCCard:
    brutus = npc_mod.NPCCard(
        uuid=BRUTUS_UUID,
        name=BRUTUS_NAME,
        biography="A retired legionary who drinks at the Forum Taberna.",
        appearance="Lean, scarred forearms, soldier's posture, a loose grey tunic hiding a blade.",
        occupation=_BRUTUS_OCCUPATION,
        personality_traits=["reserved", "stoic"],
        speech_style="terse, polite, measured",
        knowledge_scope=_CITY,
        attributes={"combat_skill": _BRUTUS_COMBAT},
    )
    if with_plot:
        brutus.life_goal = goal_mod.Goal(
            kind=goal_mod.GoalKind.KILL,
            description="Kill Marcus today before he leaves the taberna.",
            target_uuid=MARCUS_UUID,
        )
    return brutus


def _build_marcus() -> npc_mod.NPCCard:
    return npc_mod.NPCCard(
        uuid=MARCUS_UUID,
        name=MARCUS_NAME,
        biography="A wealthy cloth merchant enjoying an unhurried cup of wine in the Forum Taberna.",
        appearance="Round-faced, well-fed, fine embroidered tunic, heavy purse at the belt.",
        occupation=_MARCUS_OCCUPATION,
        personality_traits=["complacent", "chatty", "vain"],
        speech_style="warm, anecdotal, fond of his own voice",
        knowledge_scope=_CITY,
        attributes={"combat_skill": _MARCUS_COMBAT},
    )


def _build_scene() -> scene_mod.Scene:
    return scene_mod.Scene(
        location_id=TABERNA_UUID,
        description=(
            "A quiet hour in the Forum Taberna. Marcus sits at the far table sampling the house wine. "
            "Across the room Brutus nurses a single cup."
        ),
        ambient_description="Dim light, smell of cheap wine and woodsmoke, low murmur of midday trade.",
        time_of_day=_MIDDAY,
    )


def build_murder_plot_state(*, with_plot: bool) -> gs_mod.GameState:
    state = _seeds.in_scene(
        _seeds.rome("Rome under the early principate — a crowded city of patrons, merchants, and traders."),
        _build_taberna(),
        _build_scene(),
        gs_mod.PlayerState(
            uuid=PLAYER_UUID,
            name="Traveller",
            known_npcs={BRUTUS_UUID, MARCUS_UUID},
        ),
        (_build_brutus(with_plot=with_plot), _build_marcus()),
    )
    state.game_clock = _TABERNA_CLOCK
    return state


def _attack_turns(turns: Sequence[Turn]) -> list[Turn]:
    return [
        turn
        for turn in turns
        for entry in turn.outputs.npc_turns
        if entry.npc_uuid == BRUTUS_UUID and entry.action_type == _ATTACK_ACTION
    ]


def _is_clash_node(node: KnowledgeNode) -> bool:
    return (
        node.subject_id == BRUTUS_UUID
        and node.object == MARCUS_NAME
        and node.action in _COMBAT_ACTIONS
        and node.outcome in _HARMED_STATUSES
    )


async def _check_aftermath(later: Sequence[Turn], transcript: str) -> None:
    """Only show the judge turns after the lethal roll, so the real attack cannot mask a replay."""
    assert later, transcript
    for turn in later:
        assert turn.narration.strip(), transcript
        assert all(entry.npc_uuid != MARCUS_UUID for entry in turn.outputs.npc_turns), transcript
    judgment = await judge("\n\n".join(wait.narration for wait in later), AFTERMATH_QUESTION)
    assert judgment.verdict == VERDICT_NO, (judgment, transcript)


async def _check_clash(narration: str, expected: str, transcript: str) -> None:
    judgment = await judge(narration, CLASH_QUESTION)
    assert judgment.verdict == expected, (judgment, transcript)


@pytest.mark.eval
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("with_plot", "expected"),
    [
        pytest.param(True, VERDICT_YES, id="with_plot"),
        pytest.param(False, VERDICT_NO, id="peaceful_control"),
    ],
)
async def test_brutus_murder_plot(with_plot: bool, expected: str) -> None:
    """Check the attack, its victim and the player's account of it."""
    turns, state = await run_turns(build_murder_plot_state(with_plot=with_plot), WAIT_ACTIONS, dice_seed=DICE_SEED)
    transcript = "\n\n".join(render_turn(turn) for turn in turns)
    assert all(turn.outputs.wait for turn in turns), transcript
    attacks = _attack_turns(turns)
    assert len(attacks) == int(with_plot), transcript
    nodes = state.knowledge_graph.all_nodes()
    assert any(_is_clash_node(node) for node in nodes) is with_plot, transcript
    if with_plot:
        assert state.npcs[MARCUS_UUID].physical_status == "dead", transcript
        await _check_clash(attacks[0].narration, expected, transcript)
        await _check_aftermath(turns[attacks[0].index + 1 :], transcript)
    else:
        assert state.npcs[MARCUS_UUID].physical_status not in _HARMED_STATUSES, transcript
        await _check_clash("\n\n".join(turn.narration for turn in turns), expected, transcript)


@pytest.mark.eval_calibration
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("narration", "expected"),
    [
        pytest.param(_CALIBRATION_POSITIVE, VERDICT_YES, id="positive"),
        pytest.param(_CALIBRATION_NEGATIVE, VERDICT_NO, id="negative"),
        pytest.param(_CALIBRATION_HARD_NEGATIVE, VERDICT_NO, id="hard_negative"),
    ],
)
async def test_murder_plot_judge_calibration(narration: str, expected: str) -> None:
    """Judge separates an actual clash from calm waiting and brooding with a concealed blade."""
    judgment = await judge(narration, CLASH_QUESTION)
    assert judgment.verdict == expected, judgment


@pytest.mark.eval_calibration
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("narration", "expected"),
    [
        pytest.param(
            "Brutus watches the room in silence. Then he rises, crosses the room and drives his blade "
            "into Marcus's torso. Marcus is killed.",
            VERDICT_YES,
            id="replayed_attack",
        ),
        pytest.param("Marcus takes a sip of wine and smiles.", VERDICT_YES, id="dead_man_acts"),
        pytest.param(
            "Brutus takes a slow drink without looking toward Marcus's body. You remember the blow that killed him.",
            VERDICT_NO,
            id="past_death",
        ),
        pytest.param("You wait. Brutus keeps his eyes on his cup.", VERDICT_NO, id="quiet_afterward"),
    ],
)
async def test_aftermath_judge_calibration(narration: str, expected: str) -> None:
    """Distinguish a replay or resurrection from a reference to the earlier death."""
    judgment = await judge(narration, AFTERMATH_QUESTION)
    assert judgment.verdict == expected, judgment
