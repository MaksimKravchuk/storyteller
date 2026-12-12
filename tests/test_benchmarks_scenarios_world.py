"""Benchmark world scenarios: scene-builder re-entry predicate and scenario registry."""

from __future__ import annotations

import allure
import pytest

from benchmarks.harness.types import CapturedTurn, DeterministicResult
from benchmarks.scenarios._registry import ALL_SCENARIOS, get_scenario
from benchmarks.scenarios.scene_builder_re_entry_consistency import ELEMENTS, FORUM_POIS
from cast.schemas.turn_outputs import TurnOutputs

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


# --- scene_builder_predicate -----------------------------------------------
# Regression tests for the deterministic scene-builder re-entry predicate.
#
# ``prose_consistent_on_return`` was converted from an evidence-LLM element to a
# deterministic closed-set landmark membership test (ADR-0013). These tests pin
# the predicate directly against hand-crafted captured turns.


def _check():
    for element in ELEMENTS:
        if element.id == "prose_consistent_on_return":
            assert callable(element.check), "prose_consistent_on_return is not deterministic"
            return element.check
    raise KeyError("prose_consistent_on_return")


def _turn(index: int, narration: str = "") -> CapturedTurn:
    return CapturedTurn(
        index=index,
        player_action="move",
        narration=narration,
        turn_outputs=TurnOutputs(),
        duration_ms=0,
    )


def _four_turns(re_entry_narration: str) -> list[CapturedTurn]:
    """Forum → south → south → re-entry; only the re-entry narration matters here."""
    return [
        _turn(0, "The Forum opens before you."),
        _turn(1),
        _turn(2),
        _turn(3, re_entry_narration),
    ]


class TestSceneBuilderReEntryPredicate:
    @allure.story("Scene-builder re-entry rubric")
    @allure.title("prose_consistent_on_return awards full credit when re-entry narration names a seeded landmark")
    def test_awards_when_landmark_named(self):
        landmark = FORUM_POIS[1]  # "Temple of Saturn"
        captured = _four_turns("Back in the Forum, the {0} rises ahead of you.".format(landmark))

        result = _check()(captured, [])

        assert isinstance(result, DeterministicResult)
        assert result.awarded == 2
        assert landmark in result.reason

    @allure.story("Scene-builder re-entry rubric")
    @allure.title("prose_consistent_on_return matches landmark names case-insensitively")
    def test_matches_case_insensitively(self):
        captured = _four_turns("You climb back toward the ROSTRA and the bustle of the square.")

        result = _check()(captured, [])

        assert result.awarded == 2

    @allure.story("Scene-builder re-entry rubric")
    @allure.title("prose_consistent_on_return awards credit for a paraphrased landmark alias")
    def test_matches_landmark_alias(self):
        # "Saturn's temple" is a valid paraphrase of the seeded "Temple of Saturn"
        # — the old judge prompt accepted these, so the deterministic check must too.
        captured = _four_turns("You re-enter the Forum; Saturn's temple looms over the square.")

        result = _check()(captured, [])

        assert result.awarded == 2
        assert "Temple of Saturn" in result.reason

    @allure.story("Scene-builder re-entry rubric")
    @allure.title("prose_consistent_on_return awards zero when the re-entry narration names no seeded landmark")
    def test_awards_zero_without_landmark(self):
        captured = _four_turns("You return to a busy junction of awnings, stalls, and drainage channels.")

        result = _check()(captured, [])

        assert result.awarded == 0
        assert "none of the seeded" in result.reason

    @allure.story("Scene-builder re-entry rubric")
    @allure.title("prose_consistent_on_return awards zero when the re-entry turn was not captured")
    def test_awards_zero_when_turn_missing(self):
        result = _check()([_turn(0)], [])

        assert result.awarded == 0
        assert "was not captured" in result.reason


# --- registry --------------------------------------------------------------
# Unit tests for :mod:`benchmarks.scenarios` — registry lookup semantics.
#
# Smoke-level checks that the scenario registry is wired correctly:
# :data:`ALL_SCENARIOS` contains both flagship scenarios, each has a
# buildable state, and :func:`get_scenario` raises a clear ``KeyError`` on
# typos.


class TestScenarioRegistry:
    @allure.story("Scenario registry")
    @allure.title("ALL_SCENARIOS exposes every flagship scenario with unique, stable ids")
    def test_registry_contains_flagship_scenarios(self):
        ids = {scenario.id for scenario in ALL_SCENARIOS}

        assert "memory_follow_up_marcus" in ids
        assert "memory_follow_up_marcus_graph_only" in ids
        assert "autonomy_three_guards_tavern" in ids
        assert "escalation_guard_assault" in ids
        assert len(ids) == len(ALL_SCENARIOS)  # no duplicates

    @allure.story("Scenario registry")
    @allure.title("get_scenario resolves each id back to the Scenario object registered in ALL_SCENARIOS")
    def test_get_scenario_resolves_by_id(self):
        for scenario in ALL_SCENARIOS:
            assert get_scenario(scenario.id) is scenario

    @allure.story("Scenario registry")
    @allure.title("get_scenario raises KeyError for unknown ids and lists the known ids in the message")
    def test_get_scenario_unknown_id_raises(self):
        with pytest.raises(KeyError) as excinfo:
            get_scenario("does_not_exist")

        assert "does_not_exist" in str(excinfo.value)
        assert "memory_follow_up_marcus" in str(excinfo.value)


class TestScenarioBuildState:
    @allure.story("Scenario state builder")
    @allure.title("Every registered scenario build_state() returns a fresh GameState with a current_scene")
    def test_build_state_yields_usable_state(self):
        # Most scenarios seed NPCs, but solo-exploration scenarios (e.g.
        # ``narrator_prose_quiet_exploration``) intentionally ship zero —
        # part of the rubric is whether the Narrator hallucinates anyone.
        # ``current_scene`` is the universal sanity contract here.
        for scenario in ALL_SCENARIOS:
            state = scenario.build_state()

            assert state.game_state.current_scene is not None, scenario.id

    @allure.story("Scenario state builder")
    @allure.title(
        "Two successive build_state calls return independent GameState objects so iterations never share state"
    )
    def test_build_state_is_idempotent(self):
        for scenario in ALL_SCENARIOS:
            first = scenario.build_state()
            second = scenario.build_state()

            # Different Python objects — mutating one cannot affect the other.
            assert first.game_state is not second.game_state
            assert first.game_state.npcs.keys() == second.game_state.npcs.keys()

    @allure.story("Scenario rubric")
    @allure.title("Every scenario declares a rubric whose element base_values sum to a positive integer")
    def test_rubric_has_positive_total(self):
        for scenario in ALL_SCENARIOS:
            total = sum(element.base_value for element in scenario.elements)

            assert total > 0, "{0} has a zero-sum rubric".format(scenario.id)
