"""Offline checks for the return-visit memory eval seed and return conditions."""

from __future__ import annotations

from uuid import UUID

import allure

from cast.scene.schedule import is_on_shift
from evals import test_memory_return_visit as rv_eval
from models import game_state as gs_mod
from models import location as location_mod
from models import npc_card as npc_mod
from models import scene as scene_mod

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]

_PATH_UUID = UUID("99999999-9999-4999-8999-999999999999")
_OTHER_NPC_UUID = UUID("88888888-8888-4888-8888-888888888888")


def _move_to_path(
    state: gs_mod.GameState,
    *,
    connected: bool = True,
    eira_present: bool = False,
) -> gs_mod.GameState:
    path = location_mod.Location(name="Upper Village Path", description="A snowy track between turf-roofed houses.")
    path.uuid = _PATH_UUID
    state.locations[_PATH_UUID] = path
    if connected:
        state.locations[rv_eval.LANDING_UUID].connected_locations.append(_PATH_UUID)
        path.connected_locations.append(rv_eval.LANDING_UUID)
    state.player.location_id = _PATH_UUID
    seated = [scene_mod.SceneNPC(role="net-mender", uuid=rv_eval.EIRA_UUID)] if eira_present else []
    state.current_scene = scene_mod.Scene(location_id=_PATH_UUID, description="A snowy track.", npcs_present=seated)
    return state


@allure.story("Return-visit eval seed")
class TestReturnVisitSeed:
    @allure.title("Seed pins Eira to the landing on shift with empty history and registered graph node")
    def test_seed_structure(self) -> None:
        state = rv_eval.build_return_visit_state()
        eira = state.npcs[rv_eval.EIRA_UUID]
        landing = state.locations[rv_eval.LANDING_UUID]

        assert rv_eval.player_at_landing(state)
        assert rv_eval.eira_in_scene(state)
        assert rv_eval.single_eira(state)
        assert rv_eval.EIRA_UUID in landing.npcs_present
        assert rv_eval.EIRA_UUID in state.player.known_npcs
        assert rv_eval.EIRA_UUID in state.knowledge_graph.digraph
        assert eira.conversation_history == []
        assert is_on_shift(eira.occupation, state.game_time)

    @allure.title("Seed and recall prompt contain no hints or player-name leaks")
    def test_seed_and_recall_have_no_leaks(self) -> None:
        state = rv_eval.build_return_visit_state()
        eira = state.npcs[rv_eval.EIRA_UUID]
        landing = state.locations[rv_eval.LANDING_UUID]
        assert state.current_scene is not None

        haystack = " ".join(
            [
                state.player.name,
                state.setting.name,
                state.setting.summary,
                landing.name,
                landing.description,
                eira.biography,
                eira.appearance,
                state.current_scene.description,
                state.current_scene.ambient_description,
                rv_eval.INTRO_WITHOUT_FACT,
                rv_eval.RECALL_ACTION,
            ]
        ).lower()

        assert state.player.name == "Traveller"
        assert state.knowledge_graph.personal_memories_for(rv_eval.EIRA_UUID) == []
        for forbidden in ("gull", "boat", "sailed", "missing"):
            assert forbidden not in haystack


@allure.story("Return-visit eval predicates")
class TestReturnVisitPredicates:
    @allure.title("player_left_landing requires a new connected place without Eira in the scene")
    def test_player_left_landing(self) -> None:
        assert not rv_eval.player_left_landing(rv_eval.build_return_visit_state())
        assert rv_eval.player_left_landing(_move_to_path(rv_eval.build_return_visit_state()))
        assert not rv_eval.player_left_landing(_move_to_path(rv_eval.build_return_visit_state(), connected=False))
        assert not rv_eval.player_left_landing(_move_to_path(rv_eval.build_return_visit_state(), eira_present=True))

        no_scene = _move_to_path(rv_eval.build_return_visit_state())
        no_scene.current_scene = None
        assert not rv_eval.player_left_landing(no_scene)

    @allure.title("player_at_landing, eira_in_scene, and single_eira catch location drift and duplicates")
    def test_return_identity_predicates(self) -> None:
        state = _move_to_path(rv_eval.build_return_visit_state())
        assert not rv_eval.player_at_landing(state)
        assert not rv_eval.eira_in_scene(state)

        namesake_state = rv_eval.build_return_visit_state()
        namesake = npc_mod.NPCCard(name=" eira", occupation="net-mender")
        namesake.uuid = _OTHER_NPC_UUID
        namesake_state.npcs[_OTHER_NPC_UUID] = namesake
        namesake_state.current_scene = scene_mod.Scene(
            location_id=rv_eval.LANDING_UUID,
            npcs_present=[scene_mod.SceneNPC(role="net-mender", uuid=_OTHER_NPC_UUID)],
        )
        assert not rv_eval.eira_in_scene(namesake_state)
        assert not rv_eval.single_eira(namesake_state)
