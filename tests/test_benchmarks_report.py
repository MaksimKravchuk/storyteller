"""Benchmark report archives and aggregation."""

from __future__ import annotations

import dataclasses
import json
import subprocess
from unittest import mock

import allure
import pytest

from benchmarks.harness.aggregate import aggregate_reports, element_passed
from benchmarks.harness.aggregate_archive import write_aggregate
from benchmarks.harness.archive import current_git_sha, file_stem, write_report
from benchmarks.harness.types import (
    KIND_DETERMINISTIC,
    KIND_EVIDENCE_LLM,
    ElementPassRate,
    ElementScore,
    PanelMember,
    ScenarioAggregate,
    ScenarioReport,
    SkippedCandidate,
)

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


# --- archive ---------------------------------------------------------------
# Unit tests for archive I/O helpers — file_stem, write_report, git_sha.


def _report(**overrides) -> ScenarioReport:
    """Build a minimal :class:`ScenarioReport` with overridable fields."""
    defaults = {
        "scenario_id": "memory_follow_up_marcus",
        "scenario_label": "Memory follow-up",
        "iteration": 0,
        "total_base": 1,
        "total_awarded": 1,
        "element_scores": [
            ElementScore(
                element_id="e1",
                label="e1",
                kind="deterministic",
                base_value=1,
                awarded=1,
                reason="ok",
            ),
        ],
        "captured_turns": [],
        "panel": [PanelMember(provider="openai", model_id="gpt-x")],
        "skipped_panel_candidates": [
            SkippedCandidate(alias="opus", provider="anthropic", model_id="opus-4", reason="no key"),
        ],
        "engine_git_sha": "abc1234deadbeef",
        "engine_models": {"director_model": "a", "agent_model": "b", "narrator_model": "c"},
        "started_at": "2025-01-02T03:04:05",
        "duration_seconds": 1.5,
    }
    defaults.update(overrides)
    return ScenarioReport(**defaults)  # type: ignore[arg-type]


class TestFileStem:
    @allure.story("Archive naming")
    @allure.title("file_stem builds <timestamp>_<short-sha>_<scenario>_iter<N> from the report metadata")
    def test_happy_path_stem(self):
        stem = file_stem(_report(started_at="2025-01-02T03:04:05"))

        assert stem == "2025-01-02T03-04-05_abc1234_memory_follow_up_marcus_iter0"

    @allure.story("Archive naming")
    @allure.title("file_stem falls back to 'nosha' when the engine_git_sha field is empty")
    def test_missing_sha_uses_nosha(self):
        stem = file_stem(_report(started_at="2025-01-02T03:04:05", engine_git_sha=""))

        assert "nosha" in stem

    @allure.story("Archive naming")
    @allure.title("file_stem sanitises filesystem-hostile characters in scenario ids")
    def test_scenario_id_sanitised(self):
        stem = file_stem(_report(started_at="2025-01-02T03:04:05", scenario_id="a/b:c"))

        assert "a_b_c" in stem
        assert "/" not in stem
        assert ":" not in stem


class TestWriteReport:
    @allure.story("Archive I/O")
    @allure.title("write_report writes matching .json and .md artefacts into the results directory")
    def test_writes_both_files(self, tmp_path, monkeypatch):
        monkeypatch.setattr("benchmarks.harness.archive.results_dir", lambda: tmp_path)
        report = _report()

        json_path, md_path = write_report(report)

        assert json_path.is_file()
        assert md_path.is_file()
        assert json_path.suffix == ".json"
        assert md_path.suffix == ".md"
        assert json_path.stem == md_path.stem

    @allure.story("Archive I/O")
    @allure.title("write_report emits a JSON artefact whose element scores round-trip through json.loads")
    def test_json_artefact_roundtrips(self, tmp_path, monkeypatch):
        monkeypatch.setattr("benchmarks.harness.archive.results_dir", lambda: tmp_path)

        json_path, _ = write_report(_report())

        payload = json.loads(json_path.read_text(encoding="utf-8"))
        assert payload["scenario_id"] == "memory_follow_up_marcus"
        assert payload["element_scores"][0]["element_id"] == "e1"
        assert payload["skipped_panel_candidates"][0]["alias"] == "opus"


class TestCurrentGitSha:
    @allure.story("Archive metadata")
    @allure.title("current_git_sha returns the empty string when git is not installed")
    def test_missing_git_returns_empty(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(subprocess, "run", mock.Mock(side_effect=FileNotFoundError))

        assert current_git_sha() == ""

    @allure.story("Archive metadata")
    @allure.title("current_git_sha returns the stripped stdout of git rev-parse HEAD")
    def test_returns_stripped_sha(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(subprocess, "run", mock.Mock(return_value=mock.Mock(stdout="abc123\n")))

        assert current_git_sha() == "abc123"


# --- aggregate -------------------------------------------------------------
# Unit tests for cross-iteration aggregation of scenario reports.


def _element(element_id: str, *, base: int, awarded: int, kind=KIND_DETERMINISTIC) -> ElementScore:
    """Build a minimal :class:`ElementScore` for aggregation tests."""
    return ElementScore(
        element_id=element_id,
        label=element_id,
        kind=kind,
        base_value=base,
        awarded=awarded,
    )


def _report_aggregate(*, iteration: int, awarded: int, element_scores: list[ElementScore]) -> ScenarioReport:
    """Build a minimal :class:`ScenarioReport` for aggregation tests."""
    return ScenarioReport(
        scenario_id="s1",
        scenario_label="s1",
        iteration=iteration,
        total_base=5,
        total_awarded=awarded,
        element_scores=element_scores,
        captured_turns=[],
        panel=[],
        skipped_panel_candidates=[],
        engine_git_sha="abcdef1",
        engine_models={},
        started_at="2026-04-20T00:00:00+00:00",
        duration_seconds=1.0,
    )


class TestElementPassed:
    @allure.story("Aggregation")
    @allure.title("element_passed is True when awarded is at least half of base (majority credit)")
    def test_majority_credit_passes(self):
        assert element_passed(_element("e1", base=3, awarded=3))
        assert element_passed(_element("e1", base=3, awarded=2))
        assert not element_passed(_element("e1", base=3, awarded=1))
        assert not element_passed(_element("e1", base=3, awarded=0))

    @allure.story("Aggregation")
    @allure.title("element_passed is False for zero-base elements so degenerate cases cannot inflate rates")
    def test_zero_base_never_passes(self):
        assert not element_passed(_element("e1", base=0, awarded=0))


class TestAggregateReports:
    @allure.story("Aggregation")
    @allure.title("aggregate_reports computes mean, min, and max across iteration totals")
    def test_mean_min_max(self):
        reports = [
            _report_aggregate(iteration=0, awarded=3, element_scores=[_element("e1", base=5, awarded=3)]),
            _report_aggregate(iteration=1, awarded=5, element_scores=[_element("e1", base=5, awarded=5)]),
            _report_aggregate(iteration=2, awarded=4, element_scores=[_element("e1", base=5, awarded=4)]),
        ]

        result = aggregate_reports(reports)

        assert result.iterations == 3
        assert result.mean_awarded == pytest.approx(4.0)
        assert result.min_awarded == 3
        assert result.max_awarded == 5
        assert result.iteration_totals == [3, 5, 4]

    @allure.story("Aggregation")
    @allure.title("aggregate_reports reports per-element pass rates in first-seen element order")
    def test_element_pass_rates(self):
        reports = [
            _report_aggregate(
                iteration=0,
                awarded=5,
                element_scores=[
                    _element("a", base=3, awarded=3),
                    _element("b", base=2, awarded=0, kind=KIND_EVIDENCE_LLM),
                ],
            ),
            _report_aggregate(
                iteration=1,
                awarded=5,
                element_scores=[
                    _element("a", base=3, awarded=1),
                    _element("b", base=2, awarded=2, kind=KIND_EVIDENCE_LLM),
                ],
            ),
        ]

        result = aggregate_reports(reports)

        rates = {rate.element_id: rate for rate in result.element_pass_rates}
        assert list(rates) == ["a", "b"]
        assert rates["a"].passes == 1
        assert rates["a"].iterations == 2
        assert rates["b"].passes == 1

    @allure.story("Aggregation")
    @allure.title("aggregate_reports on a single iteration reports mean == min == max (covers --quick)")
    def test_single_iteration_collapses_to_point(self):
        reports = [
            _report_aggregate(iteration=0, awarded=4, element_scores=[_element("e1", base=3, awarded=3)]),
        ]

        result = aggregate_reports(reports)

        assert result.iterations == 1
        assert result.mean_awarded == pytest.approx(4.0)
        assert result.min_awarded == 4
        assert result.max_awarded == 4
        assert result.stdev_awarded == pytest.approx(float(0))

    @allure.story("Aggregation")
    @allure.title("aggregate_reports computes population stdev across iteration totals")
    def test_stdev_population(self):
        # totals = [3, 5, 4], mean = 4, variance = (1+1+0)/3 = 2/3, stdev = sqrt(2/3)
        reports = [
            _report_aggregate(iteration=0, awarded=3, element_scores=[]),
            _report_aggregate(iteration=1, awarded=5, element_scores=[]),
            _report_aggregate(iteration=2, awarded=4, element_scores=[]),
        ]

        result = aggregate_reports(reports)

        assert result.stdev_awarded == pytest.approx((2 / 3) ** 0.5)

    @allure.story("Aggregation")
    @allure.title("aggregate_reports rejects empty input so callers cannot silently produce a nonsensical summary")
    def test_empty_reports_raise(self):
        with pytest.raises(ValueError, match="at least one report"):
            aggregate_reports([])

    @allure.story("Aggregation")
    @allure.title("aggregate_reports rejects mixed scenario ids so callers cannot conflate unrelated runs")
    def test_mixed_scenarios_raise(self):
        first = _report_aggregate(iteration=0, awarded=3, element_scores=[])
        second = dataclasses.replace(
            _report_aggregate(iteration=1, awarded=3, element_scores=[]),
            scenario_id="s2",
        )

        with pytest.raises(ValueError, match="one scenario"):
            aggregate_reports([first, second])


class TestWriteAggregate:
    @allure.story("Archive")
    @allure.title("write_aggregate emits both a JSON + markdown artefact and persists the core fields")
    def test_writes_json_and_markdown(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            "benchmarks.harness.archive.results_dir",
            lambda: tmp_path,
        )
        aggregate = ScenarioAggregate(
            scenario_id="s1",
            scenario_label="Scenario One",
            iterations=3,
            total_base=5,
            mean_awarded=4.0,
            min_awarded=3,
            max_awarded=5,
            element_pass_rates=[
                ElementPassRate(element_id="e1", label="recall", base_value=3, passes=2, iterations=3),
            ],
            iteration_totals=[3, 4, 5],
            stdev_awarded=(2 / 3) ** 0.5,
        )

        json_path, md_path = write_aggregate(aggregate, "deadbee1")

        assert json_path.exists()
        assert md_path.exists()
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        assert payload["scenario_id"] == "s1"
        assert payload["mean_awarded"] == pytest.approx(4.0)
        assert payload["engine_git_sha"] == "deadbee1"
        md_content = md_path.read_text(encoding="utf-8")
        assert "Scenario One" in md_content
        assert "recall" in md_content
        assert "Stdev:" in md_content
        assert payload["stdev_awarded"] == pytest.approx((2 / 3) ** 0.5)
