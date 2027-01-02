"""Offline comparison of an NPC named in dialogue with one already in the current scene."""

import json
from unittest.mock import AsyncMock

import allure
import pytest

from cast.performers.actor import Actor
from cast.schemas.turn_outputs import TurnOutputs
from evals import test_narrator_response as response
from knowledge.query import KnowledgeQueryEngine
from models.npc_card import NPCCard
from tests import _cast_helpers, _factories, director_helpers

pytestmark = [
    allure.epic("NPC Interaction"),
    allure.feature("Dialogue routing"),
    allure.story("Following a lead in the same scene"),
]


@allure.title("Can the player address the man Akulina just pointed out? Already present = {present}")
@pytest.mark.asyncio
@pytest.mark.parametrize("present", [False, True], ids=["mentioned-only", "already-present"])
async def test_follow_akulinas_lead(present: bool) -> None:
    akulina = NPCCard(name="Акулина", occupation="прачка", biography="Служит в этом доме, читать не умеет.")
    master = NPCCard(name="Павел Иванович", occupation="барин")
    state = response.initial_state(response.PORCH, [akulina, master] if present else [akulina])
    # Script exactly the same new detail, without preloading it in Akulina's biography.
    client = _factories.make_mock_llm_client(json.dumps({"narration": response.AKULINKA, "revealed_names": ["self"]}))
    actors = {
        akulina.uuid: Actor(
            llm_client=client,
            npc=akulina,
            knowledge_query=KnowledgeQueryEngine(state.knowledge_graph),
            language="Russian",
        )
    }
    answer = "Дайте-ка взгляну, что там написано."
    if present:
        actors[master.uuid] = director_helpers.make_mock_actor(answer)
    narrator = director_helpers.make_mock_agent("…")
    stage = _cast_helpers.build_stage(
        state,
        actors=actors,
        narrator=narrator,
        memory_manager=_cast_helpers.memory_manager_with_stub_llm(state.knowledge_graph),
    )
    # Isolate addressed dialogue. Autonomous turns could otherwise supply a different speaker.
    stage.npc_turns.resolve_npc_turns = AsyncMock(return_value=[])

    async def talk(target: str, action: str) -> TurnOutputs:
        plan = director_helpers.route_plan("TALK", targets=(target,), delegate=("actor", "narrator"))
        await _cast_helpers.run_turn(stage, plan, action)
        return narrator.execute.await_args.kwargs["input_data"]

    first = await talk("прачка", response.PORCH.action)
    assert [(entry.npc_uuid, entry.response) for entry in first.dialogue] == [(akulina.uuid, response.AKULINKA)]
    if not present:
        assert "барин" not in client.send_message.call_args.kwargs["system_prompt"].lower()
    second = await talk("барин", "Обращаюсь к барину на крыльце. «Прочтёте, кому письмо?»")
    replies = [(entry.npc_uuid, entry.response) for entry in second.dialogue]
    print(
        f"Барин в сцене до разговора — {'да' if present else 'нет'}. "
        f"Реплика барина на второй ход — {replies[0][1] if replies else 'отсутствует.'}"
    )
    # Characterise current TALK behaviour (ADR-0026), not a desired failure of the player's next move.
    assert replies == ([(master.uuid, answer)] if present else [])
    assert {uid for uid, card in state.npcs.items() if card.occupation == "барин"} == (
        {master.uuid} if present else set()
    )
