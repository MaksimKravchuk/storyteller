"""A resolved NPC attack must reach the actual Narrator prompt, even on a WAIT turn."""

from unittest.mock import AsyncMock

import allure
import pytest

from cast.npc import dice
from cast.performers.narrator import Narrator
from cast.schemas.action_plan import WaitPlan
from cast.schemas.turn_outputs import DialogueEntry, TurnOutputs
from tests import _aftermath_helpers, _cast_helpers, _factories

pytestmark = [
    allure.epic("Narrative Delivery"),
    allure.feature("Narrator"),
    allure.story("Autonomous combat"),
    pytest.mark.asyncio,
]


async def _attack_prompt(language: str, outcome: dice.ContestOutcome, *, introduced: bool = True) -> str:
    state, actor, target, _ = _aftermath_helpers.make_actor_target_state()
    state.player.known_npcs.add(actor.uuid)
    if introduced:
        state.player.known_npcs.add(target.uuid)
    target.short_descriptor = "the cloth merchant"
    narrator = Narrator(llm_client=_factories.make_mock_llm_client("Scene."), language=language)
    stage = _cast_helpers.build_stage(
        state,
        narrator=narrator,
        memory_manager=_aftermath_helpers.RecordingMemoryManager(),
    )
    stage.language = language
    action = dice.NPCAction(
        npc_uuid=actor.uuid,
        npc_name=actor.name,
        action_type="ATTACK",
        target=target.name,
        action_description="I cross the room.",
        contest_roll=_cast_helpers.contest_roll(outcome),
    )
    stage.npc_turns.resolve_npc_turns = AsyncMock(return_value=[action])
    await _cast_helpers.run_turn(stage, WaitPlan(intent="wait"), "I wait")
    return _cast_helpers.last_user_message(narrator)


@allure.title("The Narrator receives the committed attack result even when the Actor only describes an approach")
@pytest.mark.parametrize(
    ("language", "outcome", "marker"),
    [
        ("English", dice.ContestOutcome.ACTOR_DOMINATES, "killed"),
        ("English", dice.ContestOutcome.ACTOR_SUCCEEDS, "wounded"),
        ("Russian", dice.ContestOutcome.ACTOR_DOMINATES, "гибель"),
        ("Russian", dice.ContestOutcome.ACTOR_SUCCEEDS, "ранение"),
    ],
)
async def test_attack_reaches_narrator(language: str, outcome: dice.ContestOutcome, marker: str) -> None:
    body = await _attack_prompt(language, outcome)
    assert "I cross the room." in body
    assert "Brutus" in body
    assert "Marcus" in body
    assert marker in body


@allure.title("Combat identifies an unmet target only by the player-visible description")
async def test_attack_gates_target_name() -> None:
    body = await _attack_prompt("English", dice.ContestOutcome.ACTOR_SUCCEEDS, introduced=False)
    assert "the cloth merchant" in body
    assert "wounded" in body
    assert "Marcus" not in body


@allure.title("A resisted attack does not announce injury or death")
async def test_resisted_attack() -> None:
    body = await _attack_prompt("English", dice.ContestOutcome.TARGET_RESISTS)
    assert "I cross the room." in body
    assert "wounded" not in body
    assert "killed" not in body


@allure.title("The next WAIT keeps the end of the prior turn and excludes dead NPCs from ambient activity")
@pytest.mark.parametrize(("language", "marker"), [("English", "Player action:"), ("Russian", "Действие игрока:")])
async def test_wait_after_death(language: str, marker: str) -> None:
    state, _, target, location = _aftermath_helpers.make_actor_target_state()
    state.player.known_npcs.add(target.uuid)
    target.physical_status = "dead"
    location.npcs_present.append(target.uuid)
    state.scene_conversation_log.append(
        {"player_action": "I wait", "response_summary": "{0}Marcus was killed.".format("The room is quiet. " * 12)},
    )
    narrator = Narrator(llm_client=_factories.make_mock_llm_client("Scene."), language=language)
    stage = _cast_helpers.build_stage(state, narrator=narrator)
    stage.language = language
    await _cast_helpers.run_turn(stage, WaitPlan(intent="wait"), "I wait again")
    body = _cast_helpers.last_user_message(narrator)
    assert "on shift nearby: marcus" not in body.lower()
    assert "on shift: marcus" not in body.lower()
    history, current = body.split(marker)
    assert "Marcus was killed." in history
    assert "Marcus was killed." not in current
    assert "I wait again" in current


@allure.title("A failed counterattack remains a distinct action when the Narrator merges replies")
@pytest.mark.parametrize(
    ("language", "cue"),
    [("English", "failed counterattack"), ("Russian", "неудачную контратаку")],
)
async def test_failed_counterattack(language: str, cue: str) -> None:
    client = _factories.make_mock_llm_client("Scene.")
    narrator = Narrator(llm_client=client, language=language)
    outputs = TurnOutputs(
        dialogue=[
            DialogueEntry(npc_name="Guard", response="I reel from the blow."),
            DialogueEntry(npc_name="Guard", response="I lunge, but you parry and I fall."),
        ],
    )
    await narrator.act(outputs, {"game_state": _factories.make_game_state(), "player_action": "I punch the guard."})
    body = _cast_helpers.last_user_message(narrator)
    assert "I reel from the blow." in body
    assert "I lunge, but you parry and I fall." in body
    assert cue in client.send_message.call_args.kwargs["system_prompt"]
