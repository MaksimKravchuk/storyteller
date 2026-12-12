"""Benchmark model-set comparison: gather, filename patterns and score."""

from __future__ import annotations

import json
from pathlib import Path

import allure
import pytest

from benchmarks.model_sets import _gather

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark model-set comparison"),
]


# --- model_sets_gather -----------------------------------------------------
# Filesystem gathering for cross-set comparison.


def _write_aggregate(path: Path, *, total_base: int, totals: list[int]) -> None:
    payload = {"iteration_totals": totals, "total_base": total_base, "iterations": len(totals)}
    path.write_text(json.dumps(payload), encoding="utf-8")


def _write_iter(path: Path, *, awarded: int, total_base: int, models: dict[str, str]) -> None:
    payload = {"total_awarded": awarded, "total_base": total_base, "engine_models": models}
    path.write_text(json.dumps(payload), encoding="utf-8")


class TestGatherBaseline:
    @allure.story("Baseline selection")
    @allure.title("When multiple baseline aggregates exist the most recent timestamp wins")
    def test_picks_most_recent_aggregate(self, tmp_path: Path) -> None:
        older = tmp_path / "2026-04-20T10-00-00_aaaaaaa_memory_follow_up_marcus_aggregate.json"
        newer = tmp_path / "2026-04-24T22-23-37_3d6410b_memory_follow_up_marcus_aggregate.json"
        _write_aggregate(older, total_base=10, totals=[1, 1, 1])
        _write_aggregate(newer, total_base=10, totals=[8, 8, 8])

        score = _gather.gather(tmp_path, "baseline", "memory_follow_up_marcus")

        assert score is not None
        assert score.iteration_totals == (8, 8, 8)

    @allure.story("Baseline selection")
    @allure.title("Returns None when no baseline aggregate is present for the scenario")
    def test_returns_none_when_absent(self, tmp_path: Path) -> None:
        assert _gather.gather(tmp_path, "baseline", "memory_follow_up_marcus") is None


class TestGatherSet:
    @allure.story("Set selection")
    @allure.title("Aggregate is preferred and engine_models is sourced from a sibling iter file")
    def test_prefers_aggregate_and_seeds_engine_models_from_iter(self, tmp_path: Path) -> None:
        aggregate = tmp_path / "set-economy__2026-04-24T22-23-37_3d6410b_memory_follow_up_marcus_aggregate.json"
        iter0 = tmp_path / "set-economy__2026-04-24T22-20-09_3d6410b_memory_follow_up_marcus_iter0.json"
        _write_aggregate(aggregate, total_base=10, totals=[6, 7, 8])
        _write_iter(iter0, awarded=6, total_base=10, models={"director_model": "gpt-5.4-nano"})

        score = _gather.gather(tmp_path, "economy", "memory_follow_up_marcus")

        assert score is not None
        assert score.iteration_totals == (6, 7, 8)
        assert score.engine_models == {"director_model": "gpt-5.4-nano"}

    @allure.story("Set selection")
    @allure.title("Falls back to per-iter payloads when no aggregate exists yet")
    def test_falls_back_to_iters_when_aggregate_missing(self, tmp_path: Path) -> None:
        iter0 = tmp_path / "set-economy__2026-04-24T22-20-09_3d6410b_memory_follow_up_marcus_iter0.json"
        iter1 = tmp_path / "set-economy__2026-04-24T22-21-12_3d6410b_memory_follow_up_marcus_iter1.json"
        _write_iter(iter0, awarded=6, total_base=10, models={"director_model": "gpt-5.4-nano"})
        _write_iter(iter1, awarded=7, total_base=10, models={"director_model": "gpt-5.4-nano"})

        score = _gather.gather(tmp_path, "economy", "memory_follow_up_marcus")

        assert score is not None
        assert score.iterations == 2
        assert score.iteration_totals == (6, 7)

    @allure.story("Set selection")
    @allure.title("Returns None when no archives match the (set, scenario) pair")
    def test_returns_none_when_no_archives(self, tmp_path: Path) -> None:
        assert _gather.gather(tmp_path, "economy", "memory_follow_up_marcus") is None

    @allure.story("Set selection")
    @allure.title("Other sets and other scenarios in the same dir are not picked up")
    def test_does_not_match_other_sets_or_scenarios(self, tmp_path: Path) -> None:
        other_set = tmp_path / "set-max__2026-04-24T22-23-37_3d6410b_memory_follow_up_marcus_aggregate.json"
        other_scenario = (
            tmp_path / "set-economy__2026-04-24T22-15-10_3d6410b_memory_follow_up_marcus_graph_only_aggregate.json"
        )
        _write_aggregate(other_set, total_base=10, totals=[9, 9, 9])
        _write_aggregate(other_scenario, total_base=10, totals=[2, 2, 2])

        assert _gather.gather(tmp_path, "economy", "memory_follow_up_marcus") is None


# --- model_sets_patterns ---------------------------------------------------
# Filename-pattern matching for the cross-set comparison report.


_BASELINE_AGG = "2026-04-24T22-23-37_3d6410b_memory_follow_up_marcus_aggregate.json"

_BASELINE_AGG_GRAPH_ONLY = "2026-04-24T22-26-43_3d6410b_memory_follow_up_marcus_graph_only_aggregate.json"

_SET_AGG = "set-economy__2026-04-24T22-23-37_3d6410b_memory_follow_up_marcus_aggregate.json"

_SET_AGG_GRAPH_ONLY = "set-max__2026-04-24T22-15-10_3d6410b_memory_follow_up_marcus_graph_only_aggregate.json"

_SET_ITER0 = "set-economy__2026-04-24T22-20-09_3d6410b_memory_follow_up_marcus_iter0.json"

_SET_ITER12 = "set-economy__2026-04-24T22-20-09_3d6410b_memory_follow_up_marcus_iter12.json"


class TestIsBaselineAggregate:
    @allure.story("Baseline detection")
    @allure.title("Untagged aggregate filenames are recognised as baseline")
    @pytest.mark.parametrize("name", [_BASELINE_AGG, _BASELINE_AGG_GRAPH_ONLY])
    def test_accepts_untagged_aggregate(self, name: str) -> None:
        scenario = "memory_follow_up_marcus_graph_only" if "graph_only" in name else "memory_follow_up_marcus"
        assert _gather.is_baseline_aggregate(name, scenario) is True

    @allure.story("Baseline detection")
    @allure.title("Set-tagged filenames are not treated as baseline")
    @pytest.mark.parametrize("name", [_SET_AGG, _SET_ITER0])
    def test_rejects_set_tagged(self, name: str) -> None:
        assert _gather.is_baseline_aggregate(name, "memory_follow_up_marcus") is False

    @allure.story("Scenario-id collision safety")
    @allure.title("Querying `marcus` does not match the `marcus_graph_only` aggregate")
    def test_rejects_scenario_id_substring_collision(self) -> None:
        assert _gather.is_baseline_aggregate(_BASELINE_AGG_GRAPH_ONLY, "memory_follow_up_marcus") is False


class TestIsSetAggregate:
    @allure.story("Set-aggregate matching")
    @allure.title("Matches the per-set aggregate for the named set and scenario")
    def test_matches_for_named_set(self) -> None:
        assert _gather.is_set_aggregate(_SET_AGG, "economy", "memory_follow_up_marcus") is True

    @allure.story("Set-aggregate matching")
    @allure.title("Baseline aggregates are rejected for any named set")
    def test_rejects_baseline(self) -> None:
        assert _gather.is_set_aggregate(_BASELINE_AGG, "economy", "memory_follow_up_marcus") is False

    @allure.story("Scenario-id collision safety")
    @allure.title("Querying `marcus` does not match the `marcus_graph_only` set aggregate")
    def test_rejects_scenario_id_substring_collision(self) -> None:
        assert _gather.is_set_aggregate(_SET_AGG_GRAPH_ONLY, "max", "memory_follow_up_marcus") is False

    @allure.story("Set-aggregate matching")
    @allure.title("A set's aggregate does not match a different set name")
    def test_rejects_other_set(self) -> None:
        assert _gather.is_set_aggregate(_SET_AGG, "max", "memory_follow_up_marcus") is False


class TestIsSetIter:
    @allure.story("Iteration matching")
    @allure.title("Iteration files match for both single-digit and multi-digit indices")
    @pytest.mark.parametrize("name", [_SET_ITER0, _SET_ITER12])
    def test_matches_single_and_multi_digit(self, name: str) -> None:
        assert _gather.is_set_iter(name, "economy", "memory_follow_up_marcus") is True

    @allure.story("Iteration matching")
    @allure.title("Aggregate filenames are not classified as iteration files")
    def test_rejects_aggregate(self) -> None:
        assert _gather.is_set_iter(_SET_AGG, "economy", "memory_follow_up_marcus") is False


# --- model_sets_score ------------------------------------------------------
# SetScore builders for cross-set comparison.


class TestSetScoreMean:
    @allure.story("Statistical properties")
    @allure.title("Empty iterations report a mean of zero rather than dividing by zero")
    def test_empty_iterations_returns_zero(self) -> None:
        score = _gather.SetScore(iterations=0, total_base=10, iteration_totals=(), engine_models={})
        assert score.mean == pytest.approx(0)

    @allure.story("Statistical properties")
    @allure.title("Mean is the arithmetic average of iteration totals")
    def test_mean_averages_iteration_totals(self) -> None:
        score = _gather.SetScore(iterations=3, total_base=10, iteration_totals=(6, 8, 7), engine_models={})
        assert score.mean == pytest.approx(7.0)


class TestFromAggregate:
    @allure.story("Aggregate parsing")
    @allure.title("Reads required keys from a well-formed aggregate payload")
    def test_reads_required_keys(self) -> None:
        payload = {"iteration_totals": [6, 8, 7], "total_base": 10, "iterations": 3}
        score = _gather.from_aggregate(payload, engine_models={"director_model": "gpt-5.4"})
        assert score.iterations == 3
        assert score.total_base == 10
        assert score.iteration_totals == (6, 8, 7)
        assert score.engine_models == {"director_model": "gpt-5.4"}

    @allure.story("Aggregate parsing")
    @allure.title("Iterations defaults to len(iteration_totals) when absent")
    def test_defaults_iterations_to_totals_length(self) -> None:
        payload = {"iteration_totals": [6, 8], "total_base": 10}
        score = _gather.from_aggregate(payload, engine_models={})
        assert score.iterations == 2

    @allure.story("Malformed-payload safety")
    @allure.title("Missing required keys raise KeyError instead of silently scoring zero")
    @pytest.mark.parametrize("missing", ["iteration_totals", "total_base"])
    def test_raises_on_missing_required_key(self, missing: str) -> None:
        payload = {"iteration_totals": [6, 8], "total_base": 10}
        payload.pop(missing)
        with pytest.raises(KeyError):
            _gather.from_aggregate(payload, engine_models={})


class TestFromIters:
    @allure.story("Iteration parsing")
    @allure.title("Derives iterations, total_base and engine_models from per-iter payloads")
    def test_derives_fields_from_payloads(self) -> None:
        iters = [
            {"total_awarded": 6, "total_base": 10, "engine_models": {"director_model": "gpt-5.4"}},
            {"total_awarded": 8, "total_base": 10, "engine_models": {"director_model": "gpt-5.4"}},
        ]
        score = _gather.from_iters(iters)
        assert score.iterations == 2
        assert score.total_base == 10
        assert score.iteration_totals == (6, 8)
        assert score.engine_models == {"director_model": "gpt-5.4"}

    @allure.story("Malformed-payload safety")
    @allure.title("Missing total_awarded raises KeyError")
    def test_raises_on_missing_total_awarded(self) -> None:
        with pytest.raises(KeyError):
            _gather.from_iters([{"total_base": 10}])

    @allure.story("Malformed-payload safety")
    @allure.title("Missing total_base raises KeyError")
    def test_raises_on_missing_total_base(self) -> None:
        with pytest.raises(KeyError):
            _gather.from_iters([{"total_awarded": 6}])
