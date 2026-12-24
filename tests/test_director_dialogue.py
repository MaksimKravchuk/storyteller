"""Tests for Director NPC dialogue deduplication and NPC generator integration."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import allure
import pytest

from models.game_state import GameState
from models.npc_card import NPCCard
from models.scene import Scene, SceneNPC
from tests.director_helpers import (
    actor_reply,
    make_director,
    make_game_state,
    make_mock_actor,
    make_mock_agent,
    make_setting,
    make_uuid,
    setup_npc,
)

pytestmark = [allure.epic("NPC Interaction"), allure.feature("Dialogue routing"), pytest.mark.asyncio]

_HOSTILE = "hostile"
_NPC_A = make_uuid("npc-1")
_NPC_B = make_uuid("npc-2")
_DOCKS = make_uuid("docks")
_MARKET = make_uuid("market")
_GEN_1 = make_uuid("gen-1")
_GEN_2 = make_uuid("gen-2")
_GUARD = "Guard"
_NIGHT_GUARD = "night guard"
_DOCK_GUARD = "dock guard"
_ACTION_TYPE = "action_type"
_TALK = "TALK"
_MOVE = "MOVE"
_TARGETS = "targets"
_NEEDS_CLARIFICATION = "needs_clarification"
_DELEGATE_TO = "delegate_to"
_ACTOR = "actor"
_NARRATOR = "narrator"


def _mood_side_effect(input_data, context, gs):
    """Side effect that sets both NPCs to hostile mood."""
    gs.npcs[_NPC_A].current_mood = _HOSTILE
    gs.npcs[_NPC_B].current_mood = _HOSTILE
    return actor_reply(text="*blocks*")


class TestDuplicateNPCNames:
    @allure.story("Addressed NPC dialogue")
    @allure.title("Actor dialogue input explicitly tells the target NPC that the player is addressing them")
    async def test_addressed_actor_receives_targeted_player_input(self):
        gs = make_game_state()
        setup_npc(gs, _NPC_A, name="Livia", occupation="stallholder", mood="")
        director = make_director(
            game_state=gs,
            route_response={
                _ACTION_TYPE: _TALK,
                _TARGETS: ("Livia",),
                _NEEDS_CLARIFICATION: False,
                _DELEGATE_TO: [_ACTOR, _NARRATOR],
            },
        )
        actor = make_mock_actor("The stallholder answers your question.")
        director._actors[_NPC_A] = actor

        await director.act("ask about the missing silver")

        dialogue_call = actor.execute.call_args_list[0]
        input_data = dialogue_call.kwargs.get("input_data") or dialogue_call.args[0]
        assert "Player is addressing you, Livia." in input_data
        assert "ask about the missing silver" in input_data

    @allure.story("Duplicate NPC names")
    @allure.title("Talking to 'the guard' when two guards share that name triggers dialogue for only one of them")
    async def test_duplicate_names_one_actor_called(self):
        gs = make_game_state()
        setup_npc(gs, _NPC_A, name=_GUARD, occupation=_NIGHT_GUARD, mood="")
        setup_npc(gs, _NPC_B, name=_GUARD, occupation=_DOCK_GUARD, mood="")
        gs.current_scene = Scene(
            location_id=_DOCKS,
            description="The docks.",
            npcs_present=[
                SceneNPC(role=_NIGHT_GUARD, uuid=_NPC_A),
                SceneNPC(role=_DOCK_GUARD, uuid=_NPC_B),
            ],
        )
        director = make_director(
            game_state=gs,
            route_response={
                _ACTION_TYPE: _TALK,
                _TARGETS: ("guard",),
                _NEEDS_CLARIFICATION: False,
                _DELEGATE_TO: [_ACTOR, _NARRATOR],
            },
        )
        director._actors[_NPC_A] = make_mock_actor("Hello.")
        director._actors[_NPC_B] = make_mock_actor("Hi there.")
        await director.act("talk to the guard")
        actors: Any = director._actors
        calls_a = actors[_NPC_A].execute.call_count
        calls_b = actors[_NPC_B].execute.call_count
        # 1 dialogue call (deduped by name); both routine guards then sit the autonomous turn out
        assert calls_a + calls_b == 1

    @allure.story("Duplicate NPC names")
    @allure.title("Attacking 'the guard' when two guards exist runs dialogue once and no redundant retaliation")
    async def test_retaliation_skips_duplicate_names(self):
        gs = make_game_state()
        setup_npc(gs, _NPC_A, name=_GUARD, occupation=_NIGHT_GUARD, attributes={"combat_skill": 5})
        setup_npc(gs, _NPC_B, name=_GUARD, occupation=_DOCK_GUARD, attributes={"combat_skill": 5})
        gs.current_scene = Scene(
            location_id=_DOCKS,
            description="The docks.",
            npcs_present=[
                SceneNPC(role=_NIGHT_GUARD, uuid=_NPC_A),
                SceneNPC(role=_DOCK_GUARD, uuid=_NPC_B),
            ],
        )
        director = make_director(
            game_state=gs,
            route_response={
                _ACTION_TYPE: "INTERACT",
                "is_aggressive": True,
                _TARGETS: ("guard",),
                _NEEDS_CLARIFICATION: False,
                _DELEGATE_TO: [_ACTOR, _NARRATOR],
            },
        )

        mood_exec = AsyncMock(
            side_effect=lambda input_data, context: _mood_side_effect(input_data, context, gs),
        )
        actor_a = make_mock_agent(None)
        actor_a.execute = mood_exec
        director._actors[_NPC_A] = actor_a
        actor_b = make_mock_agent(None)
        actor_b.execute = AsyncMock(
            side_effect=lambda input_data, context: _mood_side_effect(input_data, context, gs),
        )
        director._actors[_NPC_B] = actor_b

        from tests.test_director_retaliation import _make_aggression_stub, _run_patched

        await _run_patched(
            _make_aggression_stub(True),
            director.act("attack the guard"),
        )
        actors: Any = director._actors
        calls_a = actors[_NPC_A].execute.call_count
        calls_b = actors[_NPC_B].execute.call_count
        # 1 dialogue (deduped, name-match → only one guard) + 2 NPC turns = 3.
        # No redundant retaliation: the dialogue combat roll already resolved
        # the aggression, see test_aggressive_target_not_retaliated_twice.
        assert calls_a + calls_b == 3


@allure.story("NPC generator integration")
class TestNPCGeneratorDeduplication:
    @allure.title("Entering a scene to find a brand new target NPC calls the NPCGenerator exactly once")
    async def test_new_target_npc_generates_exactly_once(self):
        from knowledge.graph import KnowledgeGraph

        gs = GameState(setting=make_setting(), knowledge_graph=KnowledgeGraph())
        generated = NPCCard(name="Blacksmith", occupation="blacksmith")
        generated.uuid = _GEN_1

        npc_gen = AsyncMock()
        npc_gen.execute = AsyncMock(return_value=[generated])
        director = make_director(
            game_state=gs,
            route_response={
                _ACTION_TYPE: _MOVE,
                _TARGETS: ["blacksmith"],
                _NEEDS_CLARIFICATION: False,
                _DELEGATE_TO: ["scene_builder", "npc_generator", _NARRATOR],
            },
        )
        director._stage.cast.scene_builder = make_mock_agent(
            Scene(location_id=_MARKET, description="The market.", npcs_present=[]),
        )
        director._stage.cast.npc_generator = npc_gen
        await director.act("go find the blacksmith")
        assert npc_gen.execute.call_count == 1

    @allure.title("Talking to someone missing from the current scene never calls the NPCGenerator (in-scene turn)")
    async def test_in_scene_talk_never_generates(self):
        from knowledge.graph import KnowledgeGraph

        gs = GameState(setting=make_setting(), knowledge_graph=KnowledgeGraph())
        gs.current_scene = Scene(location_id=_MARKET, description="The market.", npcs_present=[])
        director = make_director(
            game_state=gs,
            route_response={
                _ACTION_TYPE: _TALK,
                _TARGETS: ["blacksmith"],
                _NEEDS_CLARIFICATION: False,
                _DELEGATE_TO: ["npc_generator", _ACTOR, _NARRATOR],
            },
        )

        await director.act("talk to the blacksmith")

        performers: Any = director._stage.cast
        performers.npc_generator.execute.assert_not_called()
        performers.scene_builder.execute.assert_not_called()
        assert gs.current_scene.npcs_present == []

    @allure.title("Talking to an NPC already in game state does not call the NPCGenerator at all")
    async def test_existing_npc_no_generator_call(self):
        gs = make_game_state()
        npc = NPCCard(name=_GUARD, occupation="city guard")
        npc.uuid = _NPC_A
        gs.npcs[_NPC_A] = npc

        npc_gen = AsyncMock()
        npc_gen.execute = AsyncMock(return_value=[])
        director = make_director(
            game_state=gs,
            route_response={
                _ACTION_TYPE: _TALK,
                _TARGETS: ("guard",),
                _NEEDS_CLARIFICATION: False,
                _DELEGATE_TO: ["npc_generator", _ACTOR, _NARRATOR],
            },
        )
        director._stage.cast.npc_generator = npc_gen
        mock_actor = make_mock_actor("Hello!")
        director._actors[_NPC_A] = mock_actor
        await director.act("talk to the guard")
        assert npc_gen.execute.call_count == 0

    @allure.title("An item name in the targets list (e.g. 'меч') never triggers NPC generation or scene insertion")
    async def test_item_target_no_npc_generation(self):
        """Item name 'меч' must NOT trigger NPCGenerator."""
        gs = make_game_state()
        setup_npc(gs, _NPC_A, name=_GUARD, occupation="city guard")

        npc_gen = AsyncMock()
        npc_gen.execute = AsyncMock(return_value=[])
        director = make_director(
            game_state=gs,
            route_response={
                _ACTION_TYPE: "INTERACT",
                "is_aggressive": True,
                _TARGETS: [_GUARD, "меч"],
                _NEEDS_CLARIFICATION: False,
                _DELEGATE_TO: [_ACTOR, _NARRATOR],
            },
        )
        director._stage.cast.npc_generator = npc_gen
        director._actors[_NPC_A] = make_mock_actor("*blocks*")

        await director.act("grab his sword")

        assert npc_gen.execute.call_count == 0
        assert gs.current_scene is not None
        scene_roles = [snpc.role for snpc in gs.current_scene.npcs_present]
        assert "меч" not in scene_roles

    @allure.title("Newly generated NPCs are announced to the narrator via the new_npcs input field")
    async def test_new_npc_announced_to_narrator(self):
        from knowledge.graph import KnowledgeGraph

        gs = GameState(setting=make_setting(), knowledge_graph=KnowledgeGraph())
        generated = NPCCard(
            name="Cassia",
            occupation="cloth merchant",
            short_descriptor="a woman behind a bolt-laden stall",
        )
        generated.uuid = _GEN_2
        director = make_director(
            game_state=gs,
            route_response={
                _ACTION_TYPE: _MOVE,
                _TARGETS: ["merchant"],
                _NEEDS_CLARIFICATION: False,
                _DELEGATE_TO: ["npc_generator", _NARRATOR],
            },
        )
        director._stage.cast.scene_builder = make_mock_agent(
            Scene(location_id=_MARKET, description="The market.", npcs_present=[]),
        )
        director._stage.cast.npc_generator = make_mock_agent([generated])
        await director.act("go to the merchant's stall")
        performers: Any = director._stage.cast
        narrator_call = performers.narrator.execute.call_args
        input_data = narrator_call.kwargs.get("input_data") or narrator_call.args[0]
        assert input_data.new_npcs
        assert any("bolt-laden stall" in desc for desc in input_data.new_npcs)
        assert all("Cassia" not in desc for desc in input_data.new_npcs)


class TestMoveToExistingNPCNoSceneRebuild:
    """MOVE targeting an NPC already present in the scene must NOT trigger
    SceneBuilder.  Observed in production: 'иду к Луций Флавий Марцелл'
    caused a full scene rebuild (3 NPCGenerator + 3 ItemGenerator calls)
    even though the NPC was already in the current scene."""

    @allure.story("Move-to-NPC routing")
    @allure.title("Moving toward an NPC already in the current scene skips both SceneBuilder and NPCGenerator")
    async def test_move_to_scene_npc_skips_scene_builder(self):
        gs = make_game_state()
        setup_npc(gs, _NPC_A, name=_GUARD, occupation="city guard")

        director = make_director(
            game_state=gs,
            route_response={
                _ACTION_TYPE: _MOVE,
                _TARGETS: [_GUARD],
                _NEEDS_CLARIFICATION: False,
                _DELEGATE_TO: [_NARRATOR, _ACTOR],
            },
        )
        director._actors[_NPC_A] = make_mock_actor("Halt!")

        await director.act("walk to the guard")

        # SceneBuilder must NOT be called — the target NPC is already here
        performers: Any = director._stage.cast
        performers.scene_builder.execute.assert_not_called()
        # NPCGenerator must NOT be called — no new NPCs needed
        performers.npc_generator.execute.assert_not_called()
