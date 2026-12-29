"""Offline unit checks for the player-appearance counterfactual eval."""

from __future__ import annotations

from unittest.mock import AsyncMock

import allure
import pytest

from cast.director.dialogue import DialogueHandler
from cast.performers.actor import Actor
from cast.schemas.turn_outputs import DialogueEntry, TurnOutputs
from evals import test_player_appearance as appearance_eval
from evals.runner import Turn
from knowledge.query import KnowledgeQueryEngine
from models.inventory import inventory_entries
from tests._factories import make_mock_llm_client

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Eval harness"),
]

_SPOILER_TOKENS = ("northern", "frontier", "barbarian", "wolf", "fur", "accent", "bjorn")


def _without_ephemeral_uuids(raw: object) -> object:
    if isinstance(raw, dict):
        return {key: _without_ephemeral_uuids(val) for key, val in raw.items() if key != "uuid"}
    if isinstance(raw, list):
        return [_without_ephemeral_uuids(item) for item in raw]
    return raw


@allure.story("Player appearance eval")
@allure.title("Counterfactual Cassia seeds differ only in player.appearance")
def test_cassia_seed_symmetry() -> None:
    foreign = appearance_eval.build_cassia_state(appearance=appearance_eval.FOREIGN_FURS_APPEARANCE)
    roman = appearance_eval.build_cassia_state(appearance=appearance_eval.ORDINARY_ROMAN_APPEARANCE)

    assert foreign.player.appearance == appearance_eval.FOREIGN_FURS_APPEARANCE
    assert roman.player.appearance == appearance_eval.ORDINARY_ROMAN_APPEARANCE
    assert foreign.player.uuid == roman.player.uuid == appearance_eval.PLAYER_UUID
    assert set(foreign.locations) == set(roman.locations) == {appearance_eval.FORUM_UUID}
    assert set(foreign.npcs) == set(roman.npcs) == {appearance_eval.CASSIA_UUID}

    foreign_dump = _without_ephemeral_uuids(foreign.model_dump(exclude={"knowledge_graph"}))
    roman_dump = _without_ephemeral_uuids(roman.model_dump(exclude={"knowledge_graph"}))
    assert isinstance(foreign_dump, dict) and isinstance(roman_dump, dict)
    foreign_dump["player"].pop("appearance")
    roman_dump["player"].pop("appearance")
    assert foreign_dump == roman_dump
    assert set(foreign.knowledge_graph.digraph.nodes) == set(roman.knowledge_graph.digraph.nodes)
    assert set(foreign.knowledge_graph.digraph.edges) == set(roman.knowledge_graph.digraph.edges)


@allure.story("Player appearance eval")
@allure.title("Seed context, player prompt, and visual appearance carry no spoiler or accent leaks")
def test_cassia_seed_has_no_leaks() -> None:
    state = appearance_eval.build_cassia_state(appearance=appearance_eval.FOREIGN_FURS_APPEARANCE)
    cassia = state.npcs[appearance_eval.CASSIA_UUID]

    assert state.player.name == "Traveller"
    assert appearance_eval.CASSIA_UUID in state.player.known_npcs
    assert "accent" not in appearance_eval.FOREIGN_FURS_APPEARANCE.lower()

    neutral_texts = (cassia.biography, state.setting.summary, appearance_eval.PLAYER_PROMPT)
    for text in neutral_texts:
        lowered = text.lower()
        for token in _SPOILER_TOKENS:
            assert token not in lowered, f"unexpected token {token!r} in {text!r}"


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
    state = appearance_eval.build_cassia_state(appearance=appearance_eval.FOREIGN_FURS_APPEARANCE)
    # A started game keeps clothes as worn items, not in ``appearance``.
    state.player.inventory = inventory_entries(
        [
            {"category": "clothing", "name": "Grey pelts", "placement": "worn"},
            {"category": "clothing", "name": "Silk undershirt", "placement": "concealed"},
        ]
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
    assert "Player is wearing: Grey pelts" in sent
    assert "Silk undershirt" not in sent
    assert appearance_eval.PLAYER_PROMPT in sent
    assert npc.conversation_history[0]["content"] == appearance_eval.PLAYER_PROMPT
