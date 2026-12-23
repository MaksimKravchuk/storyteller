"""Offline unit tests for the social NPC-autonomy eval predicates."""

from __future__ import annotations

from unittest.mock import AsyncMock
from uuid import UUID

import allure
import pytest

from cast.schemas.turn_outputs import TurnOutputs
from evals import judge, runner
from evals import test_npc_autonomy_social as social_eval
from models.scene_action_log import ActorKind, SceneActionEntry

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


@allure.story("Social autonomy predicates")
@allure.title("Only outreach from Drusilla to Livia counts")
@pytest.mark.parametrize(
    ("actor", "action", "target", "expected"),
    [
        (social_eval.DRUSILLA_UUID, "TALK", "player", False),
        (social_eval.DRUSILLA_UUID, "TALK", None, False),
        (social_eval.LIVIA_UUID, "TALK", "Livia", False),
        (social_eval.DRUSILLA_UUID, "TALK", " Livia ", True),
        (social_eval.DRUSILLA_UUID, "MOVE", "livia", True),
        (social_eval.DRUSILLA_UUID, "PERSUADE", "Livia", True),
        (social_eval.DRUSILLA_UUID, "IDLE", "Livia", False),
        (social_eval.DRUSILLA_UUID, "ATTACK", "Livia", False),
    ],
)
def test_outreach_target(actor: UUID, action: str, target: str | None, expected: bool) -> None:
    state = social_eval.build_taberna_state()
    state.scene_action_log.append(
        SceneActionEntry(
            actor_kind=ActorKind.NPC,
            actor_uuid=actor,
            actor_name=state.npcs[actor].name,
            action_type=action,
            target_name=target,
            description="Autonomous action",
            game_clock=state.game_clock,
        )
    )
    assert social_eval.drusilla_initiated(state) is expected


@allure.story("Social autonomy predicates")
@allure.title("A player sitting quietly before waiting still allows autonomous outreach")
@pytest.mark.asyncio
async def test_passive_sitting(monkeypatch: pytest.MonkeyPatch) -> None:
    state = social_eval.build_taberna_state()
    state.scene_action_log.append(
        SceneActionEntry(
            actor_kind=ActorKind.NPC,
            actor_uuid=social_eval.DRUSILLA_UUID,
            actor_name="Drusilla",
            action_type="TALK",
            target_name="Livia",
            description="Offers Livia herbs",
            game_clock=state.game_clock,
        )
    )
    turns = [
        runner.Turn(
            0,
            social_eval.WAIT_ACTIONS[0],
            "Drusilla offers herbs to Livia.",
            TurnOutputs(object_interactions=["You sit."]),
        ),
        runner.Turn(1, social_eval.WAIT_ACTIONS[1], "You wait.", TurnOutputs(wait=True)),
    ]
    monkeypatch.setattr(runner, "run_turns", AsyncMock(return_value=(turns, state)))
    monkeypatch.setattr(judge, "judge", AsyncMock(return_value=judge.Judgment(judge.VERDICT_YES, ())))
    await social_eval.test_drusilla_pursues_livia_socially()
