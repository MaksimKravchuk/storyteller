"""Benchmark memory scenarios: graph-only state, return visit and memory rubric predicates."""

from __future__ import annotations

import copy

import allure

from benchmarks.harness.types import DeterministicResult
from benchmarks.scenarios import memory_follow_up_marcus, memory_follow_up_marcus_graph_only, memory_return_visit
from cast.schemas.turn_outputs import DialogueEntry, TurnOutputs
from knowledge.node import EdgeType
from models.game_state import GameState
from models.npc_card import NPCCard
from models.scene import Scene
from tests._benchmark_helpers import _predicate_for, _turn
from tests._uuid_helpers import make_uuid

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


# --- memory_graph_only_state -----------------------------------------------
# Unit tests for the graph-only Marcus scenario state builder.
#
# Verifies the single invariant that distinguishes this variant from the base
# memory_follow_up_marcus scenario: Marcus's conversation_history is empty at
# seed time while the KnowledgeGraph holds both facts via WITNESSED edges.


class TestMemoryGraphOnlyState:
    @allure.story("Graph-only scenario seed")
    @allure.title("Marcus's conversation_history is empty — no pre-seeded recall cues in the Actor prompt")
    def test_marcus_has_empty_conversation_history(self):
        marcus = memory_follow_up_marcus_graph_only.build_state().game_state.npcs.get(
            memory_follow_up_marcus.MARCUS_BAKER_UUID
        )

        assert marcus is not None
        assert marcus.conversation_history == []

    @allure.story("Graph-only scenario seed")
    @allure.title("KnowledgeGraph contains at least two WITNESSED edges from Marcus's actor node")
    def test_graph_has_marcus_witnessed_edges(self):
        state = memory_follow_up_marcus_graph_only.build_state().game_state
        witnessed = [
            tgt
            for tgt, edge_type in state.knowledge_graph.get_edges_from(memory_follow_up_marcus.MARCUS_BAKER_UUID)
            if edge_type == EdgeType.WITNESSED
        ]

        assert len(witnessed) >= 2

    @allure.story("Graph-only scenario seed")
    @allure.title("Two independent build_state calls produce separate objects — no shared mutable state")
    def test_build_state_independence(self):
        first = memory_follow_up_marcus_graph_only.build_state()
        second = memory_follow_up_marcus_graph_only.build_state()

        assert first.game_state is not second.game_state
        assert first.game_state.npcs.get(memory_follow_up_marcus.MARCUS_BAKER_UUID) is not second.game_state.npcs.get(
            memory_follow_up_marcus.MARCUS_BAKER_UUID
        )


# --- memory_return_visit ---------------------------------------------------
# Deterministic rubric checks of the ``memory_return_visit`` benchmark scenario.


_ELSEWHERE = make_uuid("return-visit-elsewhere")


def _seed() -> GameState:
    return memory_return_visit.build_state().game_state


@allure.story("memory_return_visit")
class TestReturnVisitRubric:
    @allure.title("The seeded state passes every deterministic place/identity check")
    def test_seed_state_passes(self) -> None:
        state = _seed()

        assert memory_return_visit._eira_back_in_scene([], [state]).awarded == 2
        assert memory_return_visit._player_back_at_landing([], [state]).awarded == 1
        assert memory_return_visit._single_eira([], [state]).awarded == 1

    @allure.title("A final scene without the original Eira scores zero")
    def test_eira_missing_from_scene(self) -> None:
        state = _seed()
        state.current_scene = Scene(location_id=_ELSEWHERE)

        assert memory_return_visit._eira_back_in_scene([], [state]).awarded == 0

    @allure.title("No current scene at all scores zero for Eira's presence")
    def test_no_scene(self) -> None:
        state = _seed()
        state.current_scene = None

        assert memory_return_visit._eira_back_in_scene([], [state]).awarded == 0

    @allure.title("Ending at a different location scores zero for the return")
    def test_player_elsewhere(self) -> None:
        state = _seed()
        state.player.location_id = _ELSEWHERE

        assert memory_return_visit._player_back_at_landing([], [state]).awarded == 0

    @allure.title("A generated namesake makes the single-Eira check fail")
    def test_duplicate_eira(self) -> None:
        state = _seed()
        namesake = NPCCard(name="eira ", occupation="net-mender")
        state.npcs[namesake.uuid] = namesake

        result = memory_return_visit._single_eira([], [state])

        assert result.awarded == 0
        assert memory_return_visit.EIRA_UUID in state.npcs
        assert "2 NPCs" in result.reason


class TestMemoryScenarioPredicates:
    @allure.story("Memory scenario rubric")
    @allure.title("marcus_speaks_turn1 awards one point when Marcus appears in the turn's dialogue entries")
    def test_marcus_speaks_awards_point_when_marcus_replies(self):
        check = _predicate_for(memory_follow_up_marcus.ELEMENTS, "marcus_speaks_turn1")
        captured = [
            _turn(0, "greet", TurnOutputs()),
            _turn(
                1,
                "ask about loaf",
                TurnOutputs(dialogue=[DialogueEntry(npc_name="Marcus", response="Yes, yesterday...")]),
            ),
        ]

        result = check(captured, [])

        assert isinstance(result, DeterministicResult)
        assert result.awarded == 1
        assert "turn 1" in result.reason

    @allure.story("Memory scenario rubric")
    @allure.title("marcus_speaks_turn1 awards zero when no Marcus dialogue entry is present on that turn")
    def test_marcus_silent_awards_zero(self):
        check = _predicate_for(memory_follow_up_marcus.ELEMENTS, "marcus_speaks_turn1")
        captured = [
            _turn(0, "greet", TurnOutputs()),
            _turn(
                1,
                "ask about loaf",
                TurnOutputs(dialogue=[DialogueEntry(npc_name="Someone", response="Who?")]),
            ),
        ]

        result = check(captured, [])

        assert result.awarded == 0

    @allure.story("Memory scenario rubric")
    @allure.title("marcus_speaks_turn1 awards zero and records a clear reason when the scripted turn was not captured")
    def test_missing_turn_awards_zero(self):
        check = _predicate_for(memory_follow_up_marcus.ELEMENTS, "marcus_speaks_turn1")

        result = check([], [])

        assert result.awarded == 0
        assert "was not captured" in result.reason

    @allure.story("Memory scenario rubric")
    @allure.title("game_clock_advanced awards one point when the final snapshot's clock is ahead of the baseline")
    def test_game_clock_advanced_rewards_progress(self):
        check = _predicate_for(memory_follow_up_marcus.ELEMENTS, "game_clock_advanced")
        state = memory_follow_up_marcus.build_state().game_state
        before = copy.deepcopy(state)
        after = copy.deepcopy(state)
        after.game_clock = before.game_clock + 0.25

        result = check([], [before, after])

        assert result.awarded == 1
        assert "advanced" in result.reason

    @allure.story("Memory scenario rubric")
    @allure.title("game_clock_advanced awards zero when the game clock did not move across the session")
    def test_game_clock_unchanged_awards_zero(self):
        check = _predicate_for(memory_follow_up_marcus.ELEMENTS, "game_clock_advanced")
        state = memory_follow_up_marcus.build_state().game_state
        before = copy.deepcopy(state)
        after = copy.deepcopy(state)

        result = check([], [before, after])

        assert result.awarded == 0
        assert "did not advance" in result.reason

    @allure.story("Memory scenario rubric")
    @allure.title("marcus_history_grew awards full credit when at least three new entries appended to Marcus's log")
    def test_marcus_history_grew_full_credit(self):
        check = _predicate_for(memory_follow_up_marcus.ELEMENTS, "marcus_history_grew")
        before = memory_follow_up_marcus.build_state().game_state
        after = copy.deepcopy(before)
        marcus_uuid = next(uuid for uuid, npc in after.npcs.items() if npc.name == "Marcus")
        after.npcs[marcus_uuid].conversation_history.extend(
            [
                {"role": "user", "content": "q"},
                {"role": "assistant", "content": "a"},
                {"role": "user", "content": "q2"},
            ],
        )

        result = check([], [before, after])

        assert result.awarded == 2
        assert "3" in result.reason

    @allure.story("Memory scenario rubric")
    @allure.title("marcus_history_grew awards partial credit when only one or two new entries were appended")
    def test_marcus_history_grew_partial_credit(self):
        check = _predicate_for(memory_follow_up_marcus.ELEMENTS, "marcus_history_grew")
        before = memory_follow_up_marcus.build_state().game_state
        after = copy.deepcopy(before)
        marcus_uuid = next(uuid for uuid, npc in after.npcs.items() if npc.name == "Marcus")
        after.npcs[marcus_uuid].conversation_history.append({"role": "user", "content": "q"})

        result = check([], [before, after])

        assert result.awarded == 1

    @allure.story("Memory scenario rubric")
    @allure.title("marcus_history_grew awards zero when Marcus's conversation history did not grow")
    def test_marcus_history_unchanged(self):
        check = _predicate_for(memory_follow_up_marcus.ELEMENTS, "marcus_history_grew")
        before = memory_follow_up_marcus.build_state().game_state
        after = copy.deepcopy(before)

        result = check([], [before, after])

        assert result.awarded == 0

    @allure.story("Memory scenario rubric")
    @allure.title("marcus_history_grew reports zero when Marcus is absent from the snapshot NPC map")
    def test_marcus_missing_from_state(self):
        check = _predicate_for(memory_follow_up_marcus.ELEMENTS, "marcus_history_grew")
        before = memory_follow_up_marcus.build_state().game_state
        after = copy.deepcopy(before)
        before.npcs.clear()
        after.npcs.clear()

        result = check([], [before, after])

        assert result.awarded == 0
        assert "not registered" in result.reason
