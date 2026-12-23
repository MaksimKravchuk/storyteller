"""Offline unit checks for world-vividness and NPC-role-fidelity eval seeds and invariants."""

from __future__ import annotations

import allure
import pytest

from cast.director.decide import is_scene_entry_turn
from cast.schemas.action_plan import ExplorePlan
from evals import test_npc_role_fidelity as npc_eval
from evals import test_world_vividness as world_eval
from models.npc_card import NPCCard

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]

_FLORENCE_SPOILER_TOKENS: tuple[str, ...] = (
    "florence",
    "florentin",
    "medici",
    "arno",
    "wool",
    "silk",
    "loom",
    "guild",
    "dyer",
    "arte",
    "palazz",
    "ponte",
    "1480",
)


@allure.story("World vividness eval seed")
class TestWorldVividnessSeed:
    @allure.title("Rich and minimal vividness seeds differ strictly in Setting.summary")
    def test_only_summary_differs_between_variants(self) -> None:
        rich = world_eval.build_vividness_state(rich_summary=True)
        minimal = world_eval.build_vividness_state(rich_summary=False)

        assert rich.setting.summary != minimal.setting.summary
        assert rich.setting.model_dump(exclude={"summary", "uuid"}) == minimal.setting.model_dump(
            exclude={"summary", "uuid"},
        )
        assert rich.current_scene is None
        assert minimal.current_scene is None
        assert rich.knowledge_graph.all_nodes() == []
        assert minimal.knowledge_graph.all_nodes() == []
        assert rich.player.model_dump() == minimal.player.model_dump()
        rich_loc = rich.locations[world_eval.STREET_UUID].model_dump(
            exclude={"points_of_interest": {"__all__": {"uuid"}}},
        )
        minimal_loc = minimal.locations[world_eval.STREET_UUID].model_dump(
            exclude={"points_of_interest": {"__all__": {"uuid"}}},
        )
        assert rich_loc == minimal_loc
        assert rich.game_clock == minimal.game_clock
        assert rich.game_time == minimal.game_time

    @allure.title("Non-summary vividness seed fields and player action leak no Florence cues")
    def test_neutral_fields_contain_no_florence_spoilers(self) -> None:
        state = world_eval.build_vividness_state(rich_summary=False)
        street = state.locations[world_eval.STREET_UUID]
        poi_text = " ".join(name for poi in street.points_of_interest for name in poi.names)
        neutral_corpus = " ".join(
            (
                state.setting.name,
                state.setting.time_period,
                state.setting.region,
                state.setting.social_structure,
                " ".join(state.setting.traditions),
                " ".join(state.setting.technologies),
                state.setting.summary,
                street.name,
                street.description,
                " ".join(street.tags),
                poi_text,
                world_eval.PLAYER_ACTION,
            ),
        ).lower()

        leaked = [token for token in _FLORENCE_SPOILER_TOKENS if token in neutral_corpus]
        assert leaked == []

    @allure.title("Turn 0 deterministically enters SceneEntry for both vividness variants")
    @pytest.mark.parametrize("rich_summary", [True, False])
    def test_turn_zero_triggers_scene_entry(self, rich_summary: bool) -> None:
        state = world_eval.build_vividness_state(rich_summary=rich_summary)
        plan = ExplorePlan(intent="Survey the market street.")
        assert is_scene_entry_turn(plan, state, is_opening=False) is True


@allure.story("NPC role fidelity eval invariants")
class TestNPCRoleFidelityInvariants:
    @allure.title("Vesta plaza seed provides Roman social structure and starts without NPCs")
    def test_vesta_seed_has_social_structure_and_no_npcs(self) -> None:
        state = npc_eval.build_vesta_state()
        assert state.npcs == {}
        assert state.current_scene is not None
        assert state.current_scene.npcs_present == []
        assert "patrician senators" in state.setting.social_structure.lower()

    @allure.title("render_npc_card exposes identity, appearance, biography, and speech style")
    def test_render_npc_card_exposes_key_fields(self) -> None:
        card = NPCCard(
            name="Servius",
            occupation="blind beggar",
            appearance="Weathered features.",
            biography="Lives near the plaza.",
            speech_style="plain, brief",
        )
        rendered = npc_eval.render_npc_card(card)
        assert "NAME: Servius" in rendered
        assert "OCCUPATION: blind beggar" in rendered
        assert "APPEARANCE: Weathered features." in rendered
        assert "BIOGRAPHY: Lives near the plaza." in rendered
        assert "SPEECH STYLE: plain, brief" in rendered
