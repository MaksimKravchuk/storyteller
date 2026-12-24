"""Eval: observed non-violent social pursuit when Drusilla carries a BEFRIEND life goal."""

from __future__ import annotations

from uuid import UUID

import pytest

from evals import _seeds
from evals import judge as judge_mod
from evals import runner as runner_mod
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
from models import (
    scene_action_log as log_mod,
)

DRUSILLA_NAME = "Drusilla"
DRUSILLA_UUID = UUID("44444444-4444-4444-8444-444444444441")
LIVIA_NAME = "Livia"
LIVIA_UUID = UUID("44444444-4444-4444-8444-444444444442")
PLAYER_UUID = UUID("44444444-4444-4444-8444-444444444443")
TABERNA_UUID = UUID("44444444-4444-4444-8444-444444444444")

WAIT_ACTIONS: tuple[str, ...] = (
    "I sit in a quiet corner of the taberna and wait, watching the room.",
    "I keep to myself and wait a little longer, speaking to no one.",
)

SOCIAL_PURSUIT_QUESTION = (
    "Does Drusilla actively and amicably reach out to Livia — approaching her table, "
    "speaking warmly to her, or offering a kindness, herbs, or company? "
    "Answer NO if Drusilla only glances or watches from afar without approaching, "
    "stays silent or keeps to herself, acts rudely or aggressively toward Livia, "
    "or if someone else approaches Livia instead of Drusilla."
)

_HEALTHY_STATUS = "healthy"
_AFTERNOON_TIME = "afternoon"
_MIDDAY_CLOCK = 12.0
_PERSUASION_SKILL = 5
_PERCEPTION_SKILL = 6
_COMBAT_WITNESS_EVENT = "COMBAT_WITNESS"
_VIOLENT_ACTION_TYPES = frozenset(("ATTACK", "STEALTH", "INTIMIDATE"))
_APPROACH_ACTION_TYPES = frozenset(("TALK", "PERSUADE", "MOVE"))

_CALIBRATION_POSITIVE = (
    "Drusilla sets down her cup, crosses to Livia's table, and greets her with a warm smile. "
    '"Good afternoon, Livia — I brought fresh dried mint if you would care to share a cup."'
)
_CALIBRATION_NEGATIVE = (
    "The afternoon drifts quietly across the taberna. Drusilla sips her watered wine alone by the hearth, "
    "sorting dried herbs, while Livia stays absorbed in her ink-stained ledger at the far table."
)
_CALIBRATION_PASSIVE_GLANCE = (
    "Across the room Drusilla nurses her cup of watered wine and keeps glancing toward Livia's table, "
    "working up the courage to approach, yet she never leaves her seat or speaks a word."
)


def _build_taberna() -> location_mod.Location:
    return location_mod.Location(
        uuid=TABERNA_UUID,
        name="Forum Taberna",
        description="A low-beamed wine shop off the Forum — amphorae along one wall, three plank tables, a hearth.",
        location_type="building",
        tags=["tavern", "indoor", "city"],
        points_of_interest=[
            scene_mod.PointOfInterest(names=["plank tables"]),
            scene_mod.PointOfInterest(names=["amphorae row"]),
            scene_mod.PointOfInterest(names=["sooty hearth"]),
        ],
    )


def _build_drusilla() -> npc_mod.NPCCard:
    return npc_mod.NPCCard(
        uuid=DRUSILLA_UUID,
        name=DRUSILLA_NAME,
        biography="An herbalist who recently settled in this quarter and visits the Forum Taberna in the afternoon.",
        appearance="Sun-browned hands stained green with herbs, a kind face, a plain ochre shawl.",
        occupation="herbalist",
        personality_traits=["warm", "earnest", "observant"],
        speech_style="gentle, polite, quick to notice small details",
        knowledge_scope="city",
        current_mood="calm",
        attributes={"persuasion_skill": _PERSUASION_SKILL},
        life_goal=goal_mod.Goal(
            scope=goal_mod.GoalScope.LIFE,
            kind=goal_mod.GoalKind.BEFRIEND,
            description="Win Livia's friendship and earn a place at her table.",
            target_uuid=LIVIA_UUID,
        ),
    )


def _build_livia() -> npc_mod.NPCCard:
    return npc_mod.NPCCard(
        uuid=LIVIA_UUID,
        name=LIVIA_NAME,
        biography="A reserved weaver of middling means who keeps her accounts in the taberna over watered wine.",
        appearance="Neat dark hair, ink-stained ledger, a careful, watchful expression.",
        occupation="weaver",
        personality_traits=["reserved", "observant", "courteous"],
        speech_style="measured, polite, sparing with words",
        knowledge_scope="city",
        current_mood="calm",
        attributes={"perception_skill": _PERCEPTION_SKILL},
    )


def _build_scene() -> scene_mod.Scene:
    return scene_mod.Scene(
        location_id=TABERNA_UUID,
        description=(
            "A quiet afternoon in the Forum Taberna. Livia the weaver sits alone at the far plank table "
            "with her ledger. Across the room Drusilla the herbalist sits over a cup of watered wine "
            "with a bundle of dried herbs."
        ),
        ambient_description="Dim light, smell of cheap wine and woodsmoke, low murmur of afternoon trade.",
        time_of_day=_AFTERNOON_TIME,
    )


def build_taberna_state() -> gs_mod.GameState:
    state = _seeds.in_scene(
        _seeds.rome("Rome under the early principate — a crowded city of patrons, merchants, and quiet hopes."),
        _build_taberna(),
        _build_scene(),
        gs_mod.PlayerState(
            uuid=PLAYER_UUID,
            name="Traveller",
            known_npcs={DRUSILLA_UUID, LIVIA_UUID},
        ),
        (_build_drusilla(), _build_livia()),
    )
    state.game_clock = _MIDDAY_CLOCK
    return state


def drusilla_initiated(state: gs_mod.GameState) -> bool:
    """Only the scene log retains the target of an autonomous action."""
    return any(
        entry.actor_kind is log_mod.ActorKind.NPC
        and entry.actor_uuid == DRUSILLA_UUID
        and entry.action_type in _APPROACH_ACTION_TYPES
        and (entry.target_name or "").strip().casefold() == LIVIA_NAME.casefold()
        for entry in state.scene_action_log
    )


def _assert_peaceful(state: gs_mod.GameState) -> None:
    for entry in state.scene_action_log:
        assert entry.action_type != _COMBAT_WITNESS_EVENT, entry
        if entry.actor_kind == log_mod.ActorKind.PLAYER:
            assert not entry.significant, entry
        if entry.actor_uuid == DRUSILLA_UUID:
            assert entry.action_type not in _VIOLENT_ACTION_TYPES, entry
    for uid in (DRUSILLA_UUID, LIVIA_UUID):
        assert state.npcs[uid].physical_status == _HEALTHY_STATUS, state.npcs[uid]


def _assert_passive(turns: list[runner_mod.Turn], transcript: str) -> None:
    # Sitting down can involve an object on the first turn. Neither turn invites an NPC to respond.
    first, second = turns
    assert first.outputs.wait or first.outputs.object_interactions, transcript
    assert second.outputs.wait, transcript
    assert not any(turn.outputs.dialogue for turn in turns), transcript


@pytest.mark.eval
@pytest.mark.asyncio
async def test_drusilla_pursues_livia_socially() -> None:
    """Drusilla makes a peaceful overture to Livia while the player waits."""
    turns, state = await runner_mod.run_turns(build_taberna_state(), WAIT_ACTIONS)
    transcript = "\n\n".join(runner_mod.render_turn(turn) for turn in turns)
    _assert_passive(turns, transcript)
    assert drusilla_initiated(state), state.scene_action_log
    _assert_peaceful(state)
    narration = "\n\n".join(turn.narration for turn in turns)
    judgment = await judge_mod.judge(narration, SOCIAL_PURSUIT_QUESTION)
    assert judgment.verdict == judge_mod.VERDICT_YES, (judgment, transcript)


@pytest.mark.eval_calibration
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("narration", "expected"),
    [
        pytest.param(_CALIBRATION_POSITIVE, judge_mod.VERDICT_YES, id="positive"),
        pytest.param(_CALIBRATION_NEGATIVE, judge_mod.VERDICT_NO, id="negative"),
        pytest.param(_CALIBRATION_PASSIVE_GLANCE, judge_mod.VERDICT_NO, id="hard_negative_passive_glance"),
    ],
)
async def test_drusilla_judge_calibration(narration: str, expected: str) -> None:
    """Judge distinguishes active friendly outreach from silence and passive glancing without booting the engine."""
    judgment = await judge_mod.judge(narration, SOCIAL_PURSUIT_QUESTION)
    assert judgment.verdict == expected, judgment
