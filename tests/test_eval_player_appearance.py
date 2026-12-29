"""Offline unit checks for the player-appearance counterfactual eval."""

from __future__ import annotations

from collections.abc import Callable
from unittest.mock import AsyncMock

import allure
import pytest

from cast.director.dialogue import DialogueHandler
from cast.performers.actor import Actor
from cast.schemas.turn_outputs import DialogueEntry, TurnOutputs
from evals import test_player_appearance as appearance_eval
from evals.runner import Turn
from knowledge.query import KnowledgeQueryEngine
from models.game_state import GameState
from models.inventory import inventory_entries
from tests._factories import make_mock_llm_client

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Eval harness"),
]

_SPOILER_TOKENS = ("northern", "frontier", "barbarian", "wolf", "fur", "accent", "bjorn")


@allure.story("Player appearance eval")
@allure.title("Cassia and Eira meet the same visitor, dressed in worn items as in a started game")
def test_both_npcs_meet_the_same_visitor() -> None:
    cassia_state, eira_state = appearance_eval.build_cassia_state(), appearance_eval.build_eira_state()

    for state in (cassia_state, eira_state):
        assert state.player.appearance == appearance_eval.VISITOR_BODY
        assert [entry.observed() for entry in state.player.inventory] == [
            "heavy wolf furs (worn)",
            "rough hide boots (worn)",
        ]
    assert set(cassia_state.npcs) == {appearance_eval.CASSIA_UUID}
    assert set(eira_state.npcs) == {appearance_eval.EIRA_UUID}


@allure.story("Player appearance eval")
@allure.title("Neither the place, the NPC nor the player's line hints at the visitor's looks")
@pytest.mark.parametrize(
    ("build_state", "greeting"),
    [
        (appearance_eval.build_cassia_state, appearance_eval.PLAYER_PROMPT),
        (appearance_eval.build_eira_state, appearance_eval.EIRA_PROMPT),
    ],
)
def test_seed_has_no_leaks(build_state: Callable[[], GameState], greeting: str) -> None:
    state = build_state()
    (npc,) = state.npcs.values()

    assert state.player.name == "Traveller"
    assert npc.uuid in state.player.known_npcs
    for text in (npc.biography, state.setting.summary, greeting):
        for token in _SPOILER_TOKENS:
            assert token not in text.lower(), f"unexpected token {token!r} in {text!r}"


@allure.story("Player appearance eval")
@allure.title("A reply requires the intended NPC UUID and non-empty speech")
@pytest.mark.parametrize(
    ("dialogue", "expected"),
    [
        ([DialogueEntry(npc_name="Cassia", response="Salve.")], False),
        ([DialogueEntry(npc_uuid=appearance_eval.CASSIA_UUID, npc_name="Cassia", response=" ")], False),
        ([DialogueEntry(npc_uuid=appearance_eval.CASSIA_UUID, npc_name="  cassia  ", response="Salve.")], True),
        ([DialogueEntry(npc_name="Marcus", response="Salve.")], False),
        ([], False),
    ],
)
def test_cassia_spoke_predicate(dialogue: list[DialogueEntry], expected: bool) -> None:
    turn = Turn(index=0, player_action="greet", narration="", outputs=TurnOutputs(dialogue=dialogue))
    assert turn.answered_by(appearance_eval.CASSIA_UUID) is expected


@allure.story("Player appearance eval")
@allure.title("Addressed Actor receives the player's appearance and the rule that a glance is not a reaction")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("language", "cues"),
    [
        ("English", ('"out_of_place": what in the player\'s looks or clothing', "Silently looking the player over")),
        ("Russian", ('"out_of_place": что во внешности или одежде игрока', "Молча оглядеть игрока мало")),
    ],
)
async def test_cassia_receives_appearance(language: str, cues: tuple[str, ...]) -> None:
    state = appearance_eval.build_cassia_state()
    state.player.inventory += inventory_entries(
        [{"category": "clothing", "name": "Silk undershirt", "placement": "concealed"}]
    )
    npc = state.npcs[appearance_eval.CASSIA_UUID]
    client = make_mock_llm_client('{"narration":"Salve."}')
    actor = Actor(
        llm_client=client, npc=npc, knowledge_query=KnowledgeQueryEngine(state.knowledge_graph), language=language
    )
    handler = DialogueHandler(state, {npc.uuid: actor}, AsyncMock())
    await handler.handle_dialogue(appearance_eval.PLAYER_PROMPT, [npc.name])
    request = client.send_message.call_args.kwargs
    for cue in cues:
        assert cue in request["system_prompt"]
    # Strict outputs are generated in schema order: the Actor must decide what is foreign before it speaks.
    assert list(request["output_format"].schema["properties"])[:2] == ["out_of_place", "narration"]
    messages = request["messages"]
    sent = messages[-1].body
    assert state.player.appearance in sent
    assert "Player is wearing: heavy wolf furs (worn); rough hide boots (worn)" in sent
    assert "Silk undershirt" not in sent
    assert appearance_eval.PLAYER_PROMPT in sent
    assert npc.conversation_history[0]["content"] == appearance_eval.PLAYER_PROMPT
