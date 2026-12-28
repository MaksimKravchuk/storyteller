"""Tests for Director turn counting, scene changes, and conversation log."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import allure
import pytest

from cast.director.context import TURN_COUNTING_ACTIONS
from cast.director.routing import ACTION_TOOLS
from cast.performers.scene_builder import SceneBuilder
from cast.scene.place import place_key
from cast.schemas.action_plan import TalkPlan
from cast.schemas.responses import SceneResponse
from cast.schemas.turn_outputs import TurnOutputs
from interfaces.web.views import build_world_view
from models.location import Location
from models.scene import Scene, SceneNPC
from prompts.director_prompts import get_director_prompts
from tests._uuid_helpers import make_uuid
from tests.director_helpers import make_director, make_game_state, setup_npc
from tests.director_helpers import route_plan as _route

pytestmark = [allure.epic("Game Timeline"), allure.feature("Action routing")]

_TALK = "TALK"
_SUMMARY_MAX_LENGTH = 500


async def _run_action_check(action_type):
    """Run a single action type and verify turn_count increments."""
    gs = make_game_state()
    director = make_director(game_state=gs, route_response=_route(action_type))
    await director.act("do something")
    assert gs.turn_count == 1, f"{action_type} should increment turn_count"


@pytest.mark.asyncio
class TestTurnCounting:
    @allure.story("Turn counting")
    @allure.title("TALK actions increment the player's turn count")
    async def test_turn_increments_on_talk(self):
        director = make_director(route_response=_route(_TALK))
        await director.act("talk to someone")
        assert director._game_state.turn_count == 1

    @allure.story("Turn counting")
    @allure.title("INTERACT actions increment the player's turn count")
    async def test_turn_increments_on_interact(self):
        director = make_director(route_response=_route("INTERACT"))
        await director.act("open the door")
        assert director._game_state.turn_count == 1

    @allure.story("Turn counting")
    @allure.title("EXAMINE actions are free and do not advance the turn count")
    async def test_turn_does_not_increment_on_examine(self):
        director = make_director(route_response=_route("EXAMINE"))
        await director.act("look at the fountain")
        assert director._game_state.turn_count == 0

    @allure.story("Turn counting")
    @allure.title("OTHER free-form actions do not advance the turn count")
    async def test_turn_does_not_increment_on_other(self):
        director = make_director(route_response=_route("OTHER"))
        await director.act("hum a tune")
        assert director._game_state.turn_count == 0

    @allure.story("Clarification flow")
    @allure.title("A turn that only asks the player for clarification does not consume game time")
    async def test_turn_does_not_increment_on_clarification(self):
        director = make_director(
            route_response=_route("INTERACT", clarify=True, clarify_q="Which door?", delegate=[]),
        )
        await director.act("open door")
        assert director._game_state.turn_count == 0

    @allure.story("Turn counting")
    @allure.title("Every action type in TURN_COUNTING_ACTIONS advances the turn count by one")
    async def test_all_counting_actions_increment(self):
        await asyncio.gather(*(_run_action_check(at) for at in TURN_COUNTING_ACTIONS))


@allure.story("Scene transitions")
@pytest.mark.asyncio
class TestSceneChanges:
    @allure.title("A copied origin id cannot take station residents or objects to the square and back")
    async def test_copied_origin_on_round_trip(self) -> None:
        gs = make_game_state()
        station = Location(uuid=make_uuid("station"), name="Николаевский вокзал", object_states={"самовар": "кипит"})
        gs.locations[station.uuid] = station
        gs.player.location_id = station.uuid
        vendor = setup_npc(gs, make_uuid("npc-1"), name="Акулина", occupation="торговка", location_id=station.uuid)
        station.add_npc(vendor.uuid)
        gs.player.known_npcs.add(vendor.uuid)
        gs.current_scene = Scene(location_id=station.uuid, npcs_present=[SceneNPC(role="торговка", uuid=vendor.uuid)])
        gs.scene_number = 1
        square = "Каланчёвская площадь"
        plan = TalkPlan(intent="Прощаюсь и ухожу", targets=[vendor.name], depart_to=square)
        director = make_director(game_state=gs, route_response=plan)
        builder = SceneBuilder(llm_client=MagicMock(), language="Russian")
        director._stage.cast.scene_builder = builder
        departure = SceneResponse(location_id=place_key(station.uuid), location_name=square, description="На площади.")
        with patch.object(builder, "_send_json", new=AsyncMock(return_value=departure)):
            await director.act("Прячу письмо, прощаюсь с Акулиной и выхожу с вокзала на Каланчёвскую площадь.")

        world = build_world_view(gs)
        assert world.scene_number == 2
        assert world.map.current and world.map.current.name == square
        assert [node.id for node in world.map.connections] == [str(station.uuid)]
        assert not world.people
        assert gs.current_scene.location_id == gs.player.location_id
        assert not gs.current_scene.points_of_interest
        square_id = gs.current_scene.location_id
        assert station.connected_locations == [square_id]

        director._router.route_action = AsyncMock(return_value=_route("MOVE", direction=station.name))
        returning = SceneResponse(location_id=str(square_id), location_name="  НИКОЛАЕВСКИЙ ВОКЗАЛ ")
        with patch.object(builder, "_send_json", new=AsyncMock(return_value=returning)):
            await director.act("Возвращаюсь на Николаевский вокзал.")

        back = build_world_view(gs)
        assert back.map.current and back.map.current.id == str(station.uuid)
        assert [node.id for node in back.map.connections] == [str(square_id)]
        assert len(gs.locations) == 2
        assert [npc.uuid for npc in gs.current_scene.npcs_present] == [vendor.uuid]
        assert [poi.primary_name for poi in gs.current_scene.points_of_interest] == ["самовар (кипит)"]

    @allure.title("A farewell with a destination ends the old scene and leaves the speaker at the station")
    @pytest.mark.parametrize("verb", ["TALK", "MOVE"])
    async def test_farewell_and_departure(self, verb: str) -> None:
        gs = make_game_state()
        station = Location(uuid=make_uuid("forum"), name="Вокзал")
        gs.locations[station.uuid] = station
        gs.player.location_id = station.uuid
        anna = setup_npc(gs, make_uuid("npc-1"), name="Анна", location_id=station.uuid)
        square = "Каланчёвская площадь"
        plan = (
            TalkPlan.model_validate({"intent": "прощаюсь", "targets": [anna.name], "depart_to": square})
            if verb == _TALK
            else _route("MOVE", targets=[anna.name], direction=square, delegate=["scene_builder"])
        )
        director = make_director(game_state=gs, route_response=plan)
        performers: Any = director._stage.cast
        performers.scene_builder.execute.return_value = Scene(
            location_id=make_uuid("new"), place_name=square, description="На площади."
        )
        await director.act("Прощаюсь с Анной и выхожу через двери вокзала на Каланчёвскую площадь.")
        world = build_world_view(gs)
        assert world.scene_number == 1
        assert world.map.current and world.map.current.name == square
        assert [node.name for node in world.map.connections] == [station.name]
        assert world.people == []
        assert anna.location_id == station.uuid

    @allure.title("A charge at someone already here stays local even if scene building was suggested")
    async def test_aggressive_approach_stays_local(self) -> None:
        gs = make_game_state()
        anna = setup_npc(gs, make_uuid("npc-1"), name="Анна")
        gs.current_scene = Scene(
            location_id=make_uuid("forum"),
            description="Вокзал",
            npcs_present=[SceneNPC(role="буфетчица", uuid=anna.uuid)],
        )
        plan = _route("MOVE", targets=[anna.name], direction="к Анне", delegate=["scene_builder"], is_aggressive=True)
        director = make_director(game_state=gs, route_response=plan)
        await director.act("Бросаюсь на Анну.")
        assert gs.scene_number == 0

    @allure.title("MOVE actions increment the scene number and invoke the SceneBuilder to produce a new scene")
    async def test_move_triggers_scene_change(self):
        director = make_director(route_response=_route("MOVE"))
        assert director._game_state.scene_number == 0
        await director.act("go to the market")
        assert director._game_state.scene_number == 1
        performers: Any = director._stage.cast
        performers.scene_builder.execute.assert_called_once()

    @allure.title("EXPLORE reuses the current scene so pre-seeded or previously-generated NPCs are not orphaned")
    async def test_explore_preserves_current_scene(self):
        """KER-33: LOOK / EXPLORE in the same location+time must not rebuild.

        A rebuild discards the scene's ``SceneNPC`` UUIDs, which cuts
        pre-seeded NPCs off from ``_eligible_npcs`` on subsequent
        turns even though their ``Actor`` and ``NPCCard`` still exist
        in ``game_state``.
        """
        seeded_scene = Scene(
            location_id=make_uuid("forum"),
            description="The bustling Roman Forum.",
            npcs_present=[SceneNPC(role="guard", uuid=make_uuid("npc-seeded"))],
        )
        gs = make_game_state()
        gs.current_scene = seeded_scene
        director = make_director(game_state=gs, route_response=_route("EXPLORE"))
        await director.act("look around")
        assert gs.scene_number == 0, "EXPLORE must not increment scene_number"
        assert gs.current_scene is seeded_scene, "EXPLORE must not replace the current scene"
        performers: Any = director._stage.cast
        performers.scene_builder.execute.assert_not_called()

    @allure.title("EXPLORE on a session with no current scene falls back to building one")
    async def test_explore_builds_scene_when_none_exists(self):
        """Fresh-session fallback: when no scene has been built yet, any
        action (including EXPLORE) must materialise one — otherwise the
        turn would narrate into a void.
        """
        gs = make_game_state()
        gs.current_scene = None
        director = make_director(game_state=gs, route_response=_route("EXPLORE"))
        await director.act("explore the area")
        assert gs.scene_number == 1
        performers: Any = director._stage.cast
        performers.scene_builder.execute.assert_called_once()

    @allure.title("SLEEP actions trigger a scene change because the player wakes in a new narrative beat")
    async def test_sleep_triggers_scene_change(self):
        director = make_director(route_response=_route("SLEEP"))
        await director.act("go to sleep")
        assert director._game_state.scene_number == 1

    @allure.title("TALK actions stay within the current scene and do not re-invoke the SceneBuilder")
    async def test_talk_does_not_trigger_scene_change(self):
        director = make_director(route_response=_route(_TALK))
        await director.act("hello")
        assert director._game_state.scene_number == 0
        performers: Any = director._stage.cast
        performers.scene_builder.act.assert_not_called()

    @allure.title(
        "A scene change clears the previous scene's conversation log and starts a fresh one for the new scene"
    )
    async def test_scene_change_resets_log(self):
        gs = make_game_state()
        gs.scene_conversation_log = [
            {"player_action": "old action", "response_summary": "old", "action_type": _TALK},
        ]
        director = make_director(game_state=gs, route_response=_route("MOVE"))
        await director.act("go north")
        assert len(gs.scene_conversation_log) == 1
        assert gs.scene_conversation_log[0]["player_action"] == "go north"

    @allure.title(
        "EXAMINE actions never replace the current scene even when the LLM erroneously delegates to scene_builder"
    )
    async def test_examine_with_scene_builder_delegate_does_not_replace_scene(self):
        """Regression: LLM sometimes routes EXAMINE with scene_builder in delegate_to.

        Director must not replace the current scene in that case — only MOVE/SLEEP
        may build a new scene. Otherwise NPCs get regenerated mid-encounter.
        """
        gs = make_game_state()
        original_scene = gs.current_scene
        director = make_director(
            game_state=gs,
            route_response=_route("EXAMINE", delegate=["scene_builder", "narrator"]),
        )
        await director.act("does the guard have a weapon?")
        assert gs.scene_number == 0, "scene_number must not increment on EXAMINE"
        assert gs.current_scene is original_scene, "current_scene must not be replaced"
        performers: Any = director._stage.cast
        performers.scene_builder.execute.assert_not_called()


@pytest.mark.asyncio
class TestSceneConversationLog:
    @allure.story("Scene conversation log")
    @allure.title(
        "Each resolved action is appended to the scene conversation log with player action, type, and summary"
    )
    async def test_action_appended_to_scene_log(self):
        director = make_director(route_response=_route(_TALK))
        await director.act("hello guard")
        log = director._game_state.scene_conversation_log
        assert len(log) == 1
        assert log[0]["player_action"] == "hello guard"
        assert log[0]["action_type"] == _TALK
        assert "response_summary" in log[0]

    @allure.story("Scene conversation log")
    @allure.title("Multiple actions in the same scene accumulate as separate entries in the conversation log")
    async def test_multiple_actions_accumulate(self):
        gs = make_game_state()
        route = _route(_TALK)
        await make_director(game_state=gs, route_response=route).act("hello")
        await make_director(game_state=gs, route_response=route).act("what news?")
        await make_director(game_state=gs, route_response=route).act("examine sword")
        assert len(gs.scene_conversation_log) == 3

    @allure.story("Scene conversation log")
    @allure.title("Long narrator responses are truncated to 500 characters when stored in the scene conversation log")
    async def test_response_summary_truncated(self):
        director = make_director(route_response=_route(_TALK), narrator_response="x" * 1000)
        await director.act("say something")
        log_entry = director._game_state.scene_conversation_log[0]
        summary = log_entry["response_summary"]
        assert len(summary) == _SUMMARY_MAX_LENGTH

    @allure.story("Clarification flow")
    @allure.title("Clarification-only turns do not append anything to the scene conversation log")
    async def test_clarification_no_scene_log_append(self):
        director = make_director(
            route_response=_route("INTERACT", clarify=True, clarify_q="Which one?", delegate=[]),
        )
        await director.act("take it")
        assert len(director._game_state.scene_conversation_log) == 0


_INTENT = "return to the Forum and speak to the guard"


@allure.story("Turn intent")
class TestRoutingPlanIntent:
    @allure.title("Director routing prompt instructs the LLM to restate player intent")
    def test_routing_prompt_mentions_intent(self):
        rendered = get_director_prompts("English").action_routing.format(player_action="go back to the forum")
        assert "intent" in rendered.lower()
        assert "faithful" in rendered.lower()

    @allure.title("Every action-verb tool schema requires an intent argument")
    def test_every_action_tool_requires_intent(self):
        # `clarify` is a meta tool, not an action verb — skip it.
        verb_tools = [tool for tool in ACTION_TOOLS if tool.name != "clarify"]
        for tool in verb_tools:
            required = tool.parameters_schema.get("required", [])
            assert "intent" in required, f"{tool.name} must require 'intent'"

    @allure.title("PlanExecutor propagates ActionPlan intent onto TurnOutputs before narration")
    @pytest.mark.asyncio
    async def test_plan_intent_flows_into_turn_outputs(self):
        gs = make_game_state()
        director = make_director(
            game_state=gs,
            route_response=TalkPlan(intent=_INTENT, targets=[], delegate_to=["narrator"]),
        )

        await director.act("go back to the forum and speak to the guard")

        performers: Any = director._stage.cast
        narrator_call = performers.narrator.execute.call_args
        raw_outputs: TurnOutputs = narrator_call.kwargs["input_data"]
        assert raw_outputs.intent == _INTENT
