"""Actor perception and memory from real item evidence."""

from __future__ import annotations

from unittest.mock import AsyncMock

import allure
import pytest

from cast.director import dialogue as dlg_mod
from cast.performers.actor import Actor
from knowledge import salience as salience_presets
from knowledge.memory import MemoryManager
from knowledge.query import KnowledgeQueryEngine
from llm.message import LLMResponse
from models.inventory import inventory_entries
from models.scene import Scene, SceneNPC
from tests.director_helpers import make_game_state, make_mock_actor, make_uuid, setup_npc
from tests.test_world_items import PHONE

pytestmark = [
    pytest.mark.asyncio,
    allure.epic("Narrative Delivery"),
    allure.feature("Item perception"),
    allure.story("Dialogue wiring"),
]

_NPC = make_uuid("npc-marcus")
_FORUM = make_uuid("forum")
_REWRITE = "The stranger holds up a glowing slate and stares at you"


def _handler(era: str = "modern day"):
    gs = make_game_state()
    gs.player.origin_era = era
    setup_npc(gs, _NPC, name="Marcus", occupation="legionary")
    gs.knowledge_graph.register_actor_node(_NPC, label="Marcus (legionary)")
    gs.current_scene = Scene(
        location_id=_FORUM,
        description="The Forum.",
        npcs_present=[SceneNPC(role="legionary", uuid=_NPC)],
    )
    actor = make_mock_actor("Hail.")
    llm = AsyncMock()
    llm.send_message = AsyncMock(return_value=LLMResponse(body="Marcus is wary.", model="stub", usage={}))
    manager = MemoryManager(graph=gs.knowledge_graph, llm_client=llm)
    return gs, actor, dlg_mod.DialogueHandler(gs, {_NPC: actor}, manager)


@allure.title("Only the observer receives physical evidence, with details on inspection; hiding it clears the section")
@pytest.mark.parametrize("language", ["English", "Russian"])
@pytest.mark.parametrize("autonomous", [True, False])
async def test_visible_equipment(language, autonomous):
    gs, _, _ = _handler("")
    gs.player.inventory = inventory_entries([PHONE])
    llm = AsyncMock()
    llm.send_message.return_value = LLMResponse(body='{"narration":"Hail."}', model="stub", usage={})
    actor = Actor(
        llm_client=llm, npc=gs.npcs[_NPC], knowledge_query=KnowledgeQueryEngine(gs.knowledge_graph), language=language
    )

    async def prompt(inspection=""):
        await actor.execute("Hello", {"game_state": gs, "is_npc_turn": autonomous, "inspection": inspection})
        return llm.send_message.call_args.kwargs["system_prompt"]

    first = await prompt()
    assert "black glass slab" in first and "precisely spaced holes" not in first and "smartphone" not in first
    close = await prompt("smartphone")
    assert "precisely spaced holes" in close and "smartphone" not in close
    gs.player.inventory = inventory_entries([{**PHONE, "placement": "concealed"}])
    assert "black glass slab" not in await prompt("smartphone")


@allure.title("A repeat encounter does not create duplicate personal observations or expose the true name")
async def test_memory():
    gs, actor, handler = _handler()
    gs.player.inventory = inventory_entries([PHONE])
    for _ in range(2):
        await handler.handle_dialogue(_REWRITE, ["Marcus"], inspection="smartphone")
    sent = actor.execute.call_args.kwargs["input_data"]
    assert _REWRITE in sent and "smartphone" not in sent
    memories = KnowledgeQueryEngine(gs.knowledge_graph).get_memories_held_by(_NPC)
    encounters = [m for m in memories if "item_observation" in m.tags]
    assert len(encounters) == 1
    assert encounters[0].subject_id == gs.player.inventory[0].uuid
    assert "precisely spaced holes" in encounters[0].text
    assert encounters[0].salience == salience_presets.ANACHRONISM_ENCOUNTER
    assert "smartphone" not in encounters[0].text


@allure.title("The Actor sees ordinary worn equipment and remembers a hidden object's inspection separately")
@pytest.mark.parametrize("autonomous", [True, False])
async def test_clothes_and_past_observation(autonomous):
    gs, _, handler = _handler()
    gs.player.inventory = inventory_entries(
        [PHONE, {"name": "toga", "category": "clothing", "placement": "worn", "description": "purple border"}]
    )
    await handler.handle_dialogue("Greetings", ["Marcus"], inspection="smartphone")
    query = KnowledgeQueryEngine(gs.knowledge_graph)
    assert query.get_memories_about_subject(_NPC, gs.player.uuid)
    assert not query.get_memories_about_subject(_NPC, gs.player.inventory[1].uuid)
    gs.player.inventory.pop(0)
    llm = AsyncMock()
    llm.send_message.return_value = LLMResponse(body='{"narration":"Hello."}', model="stub", usage={})
    actor = Actor(llm_client=llm, npc=gs.npcs[_NPC], knowledge_query=query)
    await actor.execute("Hello", {"game_state": gs, "is_npc_turn": autonomous})
    prompt = llm.send_message.call_args.kwargs["system_prompt"]
    assert "purple border" in prompt
    assert "precisely spaced holes" in prompt
    assert "smartphone" not in prompt
    current = prompt.split("What you can currently perceive:")[1].split("Interpret these signs")[0]
    assert "toga" in current and "black glass slab" not in current
