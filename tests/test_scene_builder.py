"""Tests for cast.scene_builder.SceneBuilder — scene construction and context fallbacks."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import allure
import pytest

from cast import scene_builder as scene_builder_mod, scene_place as scene_place_mod
from cast.schemas.scene_response import PointOfInterestResponse, SceneResponse
from engine.game_engine import _OPENING_SCENE_PROMPT
from models import location as location_mod, npc_card as npc_card_mod, scene as scene_mod
from tests._uuid_helpers import make_uuid

SceneBuilder = scene_builder_mod.SceneBuilder
UNKNOWN_SCENE_LOCATION = scene_place_mod.UNKNOWN_SCENE_LOCATION
place_key = scene_place_mod.place_key
Location = location_mod.Location
NPCCard = npc_card_mod.NPCCard
Scene = scene_mod.Scene
SceneNPC = scene_mod.SceneNPC


pytestmark = [allure.epic("Scene & Exploration"), allure.feature("Scene Builder")]

_SEND_JSON = "_send_json"
_EXPECTED_SUMMARY_CAP = 1500


def _full_scene_payload() -> SceneResponse:
    return SceneResponse(
        location_id="forum",
        description="A crowded plaza.",
        npcs_present=["senator", "merchant"],
        points_of_interest=["statue"],
        ambient_description="murmuring crowd",
        time_of_day="morning",
    )


class TestSceneBuilder:
    @allure.story("Scene construction")
    @allure.title("SceneBuilder converts a full LLM response into a Scene with typed SceneNPC entries")
    @pytest.mark.asyncio
    async def test_full_response_produces_scene(self, game_state) -> None:
        builder = SceneBuilder(llm_client=MagicMock())
        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=_full_scene_payload())):
            scene = await builder.act("look around", {"game_state": game_state})
        assert isinstance(scene, Scene)
        # SceneResponse.location_id is the LLM-emitted str "forum"; SceneBuilder
        # rewrites it through coerce_scene_location_id to the all-zero sentinel.
        from cast.scene_place import UNKNOWN_SCENE_LOCATION

        assert scene.location_id == UNKNOWN_SCENE_LOCATION
        assert scene.description == "A crowded plaza."
        assert len(scene.npcs_present) == 2
        assert all(isinstance(npc, SceneNPC) for npc in scene.npcs_present)
        assert [npc.role for npc in scene.npcs_present] == ["senator", "merchant"]
        assert [poi.primary_name for poi in scene.points_of_interest] == ["statue"]
        assert scene.ambient_description == "murmuring crowd"
        assert scene.time_of_day == "morning"

    @allure.story("Scene construction")
    @allure.title("SceneBuilder accepts dict-form POIs so head-noun aliases flow through to PointOfInterest.names")
    @pytest.mark.asyncio
    async def test_poi_dict_form_preserves_head_aliases(self, game_state) -> None:
        builder = SceneBuilder(llm_client=MagicMock())
        payload = SceneResponse(
            points_of_interest=[
                PointOfInterestResponse(
                    names=["a wooden notice board with wax-sealed scrolls", "notice board", "board"],
                ),
                "a plain torch",
            ],
        )
        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=payload)):
            scene = await builder.act("look", {"game_state": game_state})
        first, second = scene.points_of_interest
        assert first.names == ["a wooden notice board with wax-sealed scrolls", "notice board", "board"]
        assert first.primary_name == "a wooden notice board with wax-sealed scrolls"
        assert second.names == ["a plain torch"]

    @allure.story("Scene construction")
    @allure.title("SceneBuilder defaults every optional scene field when the LLM response is empty")
    @pytest.mark.asyncio
    async def test_empty_response_defaults(self, game_state) -> None:
        builder = SceneBuilder(llm_client=MagicMock())
        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=SceneResponse())):
            scene = await builder.act("look", {"game_state": game_state})
        from cast.scene_place import UNKNOWN_SCENE_LOCATION

        assert scene.location_id == UNKNOWN_SCENE_LOCATION
        assert scene.description == ""
        assert scene.npcs_present == []
        assert scene.points_of_interest == []
        assert scene.ambient_description == ""
        assert scene.time_of_day == game_state.game_time

    @allure.story("Context truncation")
    @allure.title("SceneBuilder truncates the setting summary to 1500 characters before injecting it into the prompt")
    @pytest.mark.asyncio
    async def test_setting_summary_truncation(self, game_state) -> None:
        game_state.setting.summary = "x" * 2000
        builder = SceneBuilder(llm_client=MagicMock())
        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=SceneResponse())):
            await builder.act("look", {"game_state": game_state})
        injected = builder._system_prompt_vars["setting_summary"]
        assert len(injected) == _EXPECTED_SUMMARY_CAP

    @allure.story("Current location")
    @allure.title("SceneBuilder uses the 'Starting area' placeholder when no current scene is set on game state")
    @pytest.mark.asyncio
    async def test_starting_area_fallback(self, game_state) -> None:
        game_state.current_scene = None
        builder = SceneBuilder(llm_client=MagicMock())
        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=SceneResponse())):
            await builder.act("look", {"game_state": game_state})
        assert builder._system_prompt_vars["current_location"] == "Starting area"

    @allure.story("Current location")
    @allure.title("SceneBuilder uses the current scene's description as the current_location context variable")
    @pytest.mark.asyncio
    async def test_uses_current_scene_description(self, game_state) -> None:
        game_state.current_scene = Scene(location_id=make_uuid("home"), description="A warm hearth.")
        builder = SceneBuilder(llm_client=MagicMock())
        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=SceneResponse())):
            await builder.act("look", {"game_state": game_state})
        assert builder._system_prompt_vars["current_location"] == "A warm hearth."

    @allure.story("NPC construction")
    @allure.title("SceneBuilder asks social-investigation openings for an actionable contact")
    @pytest.mark.asyncio
    async def test_social_investigation_opening_prompt_requests_actionable_contact(self, game_state) -> None:
        builder = SceneBuilder(llm_client=MagicMock())
        send_json = AsyncMock(return_value=SceneResponse())
        with patch.object(builder, _SEND_JSON, new=send_json):
            await builder.act("open with a social investigation in the market", {"game_state": game_state})

        call_args = send_json.await_args
        assert call_args is not None
        prompt = call_args.args[0]
        assert "actual setting/premise" in prompt
        assert "social investigation" in prompt
        assert "actionable contact" in prompt
        assert "named vendor" in prompt
        assert "immediate path to one" in prompt

    @allure.story("NPC construction")
    @allure.title("Social-investigation openings surface an actionable contact even when the LLM omits one")
    @pytest.mark.asyncio
    async def test_social_investigation_opening_adds_visible_contact_from_premise(self, game_state) -> None:
        game_state.setting.summary = (
            "A citywide murder investigation where the player must gather rumors, "
            "question witnesses, and bargain for testimony in a crowded market."
        )
        builder = SceneBuilder(llm_client=MagicMock())
        payload = SceneResponse(
            description="The market wakes under canvas awnings.",
            points_of_interest=["a public fountain"],
        )

        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=payload)):
            scene = await builder.act("Look around and describe the starting scene.", {"game_state": game_state})

        assert [npc.role for npc in scene.npcs_present] == ["Aurelia, approachable local contact"]
        assert "ask about rumors" in scene.description

    @allure.story("NPC construction")
    @allure.title("Generic NPC lists do not suppress the social-investigation opening contact fallback")
    @pytest.mark.asyncio
    async def test_social_investigation_opening_adds_contact_when_only_generic_npcs_exist(self, game_state) -> None:
        game_state.setting.summary = (
            "A citywide murder investigation where the player must gather rumors, "
            "question witnesses, and bargain for testimony in a crowded market."
        )
        builder = SceneBuilder(llm_client=MagicMock())
        payload = SceneResponse(
            description="The market churns with bodies and haggling stalls.",
            npcs_present=["crowd", "passers-by", "merchant", "vendors", "guard", "scribe", "clerk", "beggar"],
            points_of_interest=["a public fountain"],
        )

        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=payload)):
            scene = await builder.act("Look around and describe the starting scene.", {"game_state": game_state})

        assert [npc.role for npc in scene.npcs_present] == [
            "crowd",
            "passers-by",
            "merchant",
            "vendors",
            "guard",
            "scribe",
            "clerk",
            "beggar",
            "Aurelia, approachable local contact",
        ]
        assert "ask about rumors" in scene.description

    @allure.story("NPC construction")
    @allure.title("Russian social-investigation openings use localized deterministic fallback contact text")
    @pytest.mark.asyncio
    async def test_russian_social_investigation_opening_adds_localized_contact(self, game_state) -> None:
        game_state.setting.summary = (
            "Городское расследование убийства, где игрок собирает слухи, ищет свидетелей и показания на шумном рынке."
        )
        builder = SceneBuilder(llm_client=MagicMock(), language="Russian")
        payload = SceneResponse(description="Рынок просыпается под полотняными навесами.")

        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=payload)):
            scene = await builder.act("Look around and describe the starting scene.", {"game_state": game_state})

        assert [npc.role for npc in scene.npcs_present] == ["Аврелия, местная собеседница"]
        assert "спросить о слухах" in scene.description

    @allure.story("NPC construction")
    @allure.title("Social affordance fallback is keyed to the premise, not synthetic opening prompt wording")
    @pytest.mark.asyncio
    async def test_social_investigation_prompt_text_alone_does_not_add_contact(self, game_state) -> None:
        game_state.setting.summary = "A solitary wilderness survival trek across an empty glacier."
        builder = SceneBuilder(llm_client=MagicMock())

        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=SceneResponse())):
            scene = await builder.act(_OPENING_SCENE_PROMPT, {"game_state": game_state})

        assert scene.npcs_present == []
        assert "ask about rumors" not in scene.description

    @allure.story("NPC construction")
    @allure.title("SceneBuilder turns each npcs_present string into a SceneNPC whose uuid starts as None")
    @pytest.mark.asyncio
    async def test_npcs_present_uuid_none(self, game_state) -> None:
        builder = SceneBuilder(llm_client=MagicMock())
        payload = SceneResponse(npcs_present=["guard"])
        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=payload)):
            scene = await builder.act("look", {"game_state": game_state})
        assert scene.npcs_present[0].uuid is None
        assert scene.npcs_present[0].role == "guard"

    @allure.story("Persistent world changes")
    @allure.title("SceneBuilder omits the persistent_world_changes section when no scene_state deltas exist")
    @pytest.mark.asyncio
    async def test_no_deltas_section_omitted(self, game_state) -> None:
        builder = SceneBuilder(llm_client=MagicMock())
        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=SceneResponse())):
            await builder.act("look", {"game_state": game_state})
        rendered_system = builder.system_prompt_template.render(**builder._system_prompt_vars)
        assert "Persistent world changes" not in rendered_system

    @allure.story("Persistent world changes")
    @allure.title("SceneBuilder injects scene_state deltas grouped by location_id into the system prompt")
    @pytest.mark.asyncio
    async def test_deltas_injected_into_system_prompt(self, game_state) -> None:
        from knowledge.scene_state import record_scene_delta

        record_scene_delta(
            game_state.knowledge_graph,
            location_id=make_uuid("tavern"),
            delta_text="The front window is broken.",
        )
        record_scene_delta(
            game_state.knowledge_graph,
            location_id=make_uuid("forum"),
            delta_text="The statue of Jupiter is toppled.",
        )
        builder = SceneBuilder(llm_client=MagicMock())
        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=SceneResponse())):
            await builder.act("look", {"game_state": game_state})

        rendered_system = builder.system_prompt_template.render(**builder._system_prompt_vars)
        assert "Persistent world changes" in rendered_system
        # Deltas are keyed by the short place id the Scene Builder sees in "Known places".
        assert "{0}: The front window is broken.".format(make_uuid("tavern").hex[:8]) in rendered_system
        assert "{0}: The statue of Jupiter is toppled.".format(make_uuid("forum").hex[:8]) in rendered_system


class TestSceneBuilderKnownPlaces:
    @allure.story("Known places")
    @allure.title("A response naming a known place's short id lands the scene in that Location")
    @pytest.mark.asyncio
    async def test_known_place_id_resolves(self, game_state) -> None:
        landing = Location(name="Landing")
        game_state.locations[landing.uuid] = landing
        builder = SceneBuilder(llm_client=MagicMock())
        payload = SceneResponse(location_id=place_key(landing.uuid), location_name="the landing")
        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=payload)):
            scene = await builder.act("walk back to the landing", {"game_state": game_state})
        assert scene.location_id == landing.uuid
        assert scene.place_name == "the landing"

    @allure.story("Known places")
    @allure.title("A response with a new snake_case id keeps the sentinel and carries the new place's name")
    @pytest.mark.asyncio
    async def test_new_place_keeps_sentinel_and_name(self, game_state) -> None:
        builder = SceneBuilder(llm_client=MagicMock())
        payload = SceneResponse(location_id="upper_village_path", location_name="Upper village path")
        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=payload)):
            scene = await builder.act("walk up the path", {"game_state": game_state})
        assert scene.location_id == UNKNOWN_SCENE_LOCATION
        assert scene.place_name == "Upper village path"

    @allure.story("Known places")
    @allure.title("The system prompt lists known places with the people there now, in both locales")
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("language", "header"), [("English", "Known places"), ("Russian", "Известные места")])
    async def test_known_places_reach_system_prompt(self, game_state, language: str, header: str) -> None:
        landing = Location(name="Landing")
        game_state.locations[landing.uuid] = landing
        game_state.player.location_id = landing.uuid
        eira = NPCCard(name="Eira", occupation="net-mender", location_id=landing.uuid)
        game_state.npcs[eira.uuid] = eira
        landing.add_npc(eira.uuid)
        game_state.player.known_npcs.add(eira.uuid)
        builder = SceneBuilder(llm_client=MagicMock(), language=language)
        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=SceneResponse())):
            await builder.act("look", {"game_state": game_state})
        rendered = builder.system_prompt_template.render(**builder._system_prompt_vars)
        assert header in rendered
        assert "- id {0}: Landing (the player is here now)".format(place_key(landing.uuid)) in rendered
        assert "Eira (net-mender)" in rendered
