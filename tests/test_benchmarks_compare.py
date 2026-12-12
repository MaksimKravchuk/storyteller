"""Benchmark comparison commands: compare, stdev classification, PR comment and narration diff."""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path

import allure
import pytest

from benchmarks.cli import _auto_compare, _compare, _main, _narration_diff, _pr_comment, _pr_comment_tables
from benchmarks.harness import baselines
from benchmarks.harness.bayes._report import verdict_for_scenario
from tests._benchmark_helpers import _aggregate_dict, _pin_baseline, _rate

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


# --- compare_command -------------------------------------------------------
# Unit tests for the `benchmarks compare` command and its classifiers.


def _aggregate_payload(*, scenario_id="memory", mean=7.0, low_high=(6, 8), stdev=0.5, element_pass_rates=None):
    """Build a synthetic aggregate payload for compare_command tests."""
    iterations = 3
    low, high = low_high
    return {
        "scenario_id": scenario_id,
        "scenario_label": scenario_id,
        "iterations": iterations,
        "total_base": 10,
        "mean_awarded": mean,
        "min_awarded": low,
        "max_awarded": high,
        "stdev_awarded": stdev,
        "iteration_totals": [low, high, high],
        "element_pass_rates": element_pass_rates
        or [
            {
                "element_id": "e1",
                "label": "recall",
                "base_value": 3,
                "passes": 2,
                "iterations": iterations,
            },
        ],
    }


def _write_aggregate(path, **overrides):
    """Write a synthetic aggregate JSON file using overrides over the default payload."""
    path.write_text(json.dumps(_aggregate_payload(**overrides)), encoding="utf-8")


class TestClassifyRange:
    @allure.story("Compare command")
    @allure.title("non-overlapping current-max < baseline-min is classified as regression")
    def test_regression_when_current_max_below_baseline_min(self):
        assert _compare.classify_range(6, 8, 3, 5) == "regression"

    @allure.story("Compare command")
    @allure.title("non-overlapping current-min > baseline-max is classified as improvement")
    def test_improvement_when_current_min_above_baseline_max(self):
        assert _compare.classify_range(3, 5, 6, 8) == "improvement"

    @allure.story("Compare command")
    @allure.title("overlapping ranges are classified as noise — the signal is absent")
    def test_overlap_is_noise(self):
        assert _compare.classify_range(4, 8, 5, 9) == "noise"
        assert _compare.classify_range(5, 9, 4, 8) == "noise"
        assert _compare.classify_range(4, 8, 4, 8) == "noise"


class TestClassifyPassRate:
    @allure.story("Compare command")
    @allure.title("3/3 baseline → 1/3 current is a regression (majority → minority)")
    def test_regression_on_majority_loss(self):
        pair = _compare.PassRatePair(label="e", baseline_passes=3, baseline_iters=3, current_passes=1, current_iters=3)
        assert _compare.classify_pass_rate(pair) == "regression"

    @allure.story("Compare command")
    @allure.title("2/3 baseline → 3/3 current is noise — both sides remain in the majority")
    def test_noise_when_both_majority(self):
        pair = _compare.PassRatePair(label="e", baseline_passes=2, baseline_iters=3, current_passes=3, current_iters=3)
        assert _compare.classify_pass_rate(pair) == "noise"

    @allure.story("Compare command")
    @allure.title("1/3 baseline → 3/3 current is an improvement (minority → majority)")
    def test_improvement_on_majority_gain(self):
        pair = _compare.PassRatePair(label="e", baseline_passes=1, baseline_iters=3, current_passes=3, current_iters=3)
        assert _compare.classify_pass_rate(pair) == "improvement"

    @allure.story("Compare command")
    @allure.title("Zero-iteration inputs render as - rather than silently claiming noise")
    def test_zero_iters_renders_dash(self):
        pair = _compare.PassRatePair(label="e", baseline_passes=0, baseline_iters=0, current_passes=0, current_iters=0)
        assert _compare.classify_pass_rate(pair) == "-"


class TestCompareCommand:
    @allure.story("Compare command")
    @allure.title("compare_command prints baseline/current headers and a per-element pass-rate table")
    def test_happy_path_prints_table(self, tmp_path, capsys):
        baseline = tmp_path / "baseline.json"
        current = tmp_path / "current.json"
        _write_aggregate(
            baseline,
            mean=8.0,
            low_high=(7, 9),
            element_pass_rates=[
                {"element_id": "e1", "label": "recall", "base_value": 3, "passes": 3, "iterations": 3},
            ],
        )
        _write_aggregate(
            current,
            mean=3.0,
            low_high=(2, 4),
            element_pass_rates=[
                {"element_id": "e1", "label": "recall", "base_value": 3, "passes": 0, "iterations": 3},
            ],
        )
        args = argparse.Namespace(baseline=str(baseline), current=str(current))

        exit_code = _compare.compare_command(args)
        out = capsys.readouterr().out

        assert exit_code == 0
        assert "Baseline:" in out
        assert "Current" in out
        assert "stdev=" in out
        assert "regression" in out
        assert "recall" in out
        assert "3/3 → 0/3" in out

    @allure.story("Compare command")
    @allure.title("overlapping scenario ranges render as noise in the scenario verdict")
    def test_scenario_verdict_noise_on_overlap(self, tmp_path, capsys):
        baseline = tmp_path / "baseline.json"
        current = tmp_path / "current.json"
        _write_aggregate(baseline, mean=7.0, low_high=(6, 8))
        _write_aggregate(current, mean=7.5, low_high=(7, 9))
        args = argparse.Namespace(baseline=str(baseline), current=str(current))

        _compare.compare_command(args)

        assert "noise" in capsys.readouterr().out

    @allure.story("Compare command")
    @allure.title("compare_command raises FileNotFoundError when a report path does not exist")
    def test_missing_report_raises(self, tmp_path):
        args = argparse.Namespace(
            baseline=str(tmp_path / "missing.json"),
            current=str(tmp_path / "also-missing.json"),
        )

        with pytest.raises(FileNotFoundError, match="not found"):
            _compare.compare_command(args)

    @allure.story("Compare command")
    @allure.title("compare_command raises ValueError with file context when a report is not valid JSON")
    def test_invalid_json_raises_with_context(self, tmp_path):
        broken = tmp_path / "broken.json"
        broken.write_text("{not valid", encoding="utf-8")
        good = tmp_path / "good.json"
        _write_aggregate(good)
        args = argparse.Namespace(baseline=str(broken), current=str(good))

        with pytest.raises(ValueError, match="not valid JSON"):
            _compare.compare_command(args)

    @allure.story("Compare command")
    @allure.title("compare_command rejects per-iteration reports with a clear error")
    def test_rejects_per_iteration_report(self, tmp_path):
        per_iter = tmp_path / "per_iter.json"
        per_iter.write_text(
            json.dumps({"scenario_id": "x", "iteration": 0, "total_awarded": 1, "total_base": 2}),
            encoding="utf-8",
        )
        good = tmp_path / "good.json"
        _write_aggregate(good)
        args = argparse.Namespace(baseline=str(per_iter), current=str(good))

        with pytest.raises(ValueError, match="per-iteration"):
            _compare.compare_command(args)


# --- classify_stdev --------------------------------------------------------
# Unit tests for :func:`classify_stdev_overlap` — the k-sigma overlap rule.


class TestClassifyStdevOverlap:
    @allure.story("Auto-compare")
    @allure.title("regression when current's k-sigma upper band sits strictly below baseline's lower band")
    def test_regression_non_overlap(self):
        # baseline 8 ± 1 = [7, 9]; current 5 ± 1 = [4, 6]; 6 < 7 → regression
        assert _compare.classify_stdev_overlap(8.0, 1.0, 5.0, 1.0) == "regression"

    @allure.story("Auto-compare")
    @allure.title("improvement when current's k-sigma lower band sits strictly above baseline's upper band")
    def test_improvement_non_overlap(self):
        # baseline 5 ± 1 = [4, 6]; current 8 ± 1 = [7, 9]; 7 > 6 → improvement
        assert _compare.classify_stdev_overlap(5.0, 1.0, 8.0, 1.0) == "improvement"

    @allure.story("Auto-compare")
    @allure.title("noise when k-sigma bands overlap (even partially)")
    def test_noise_overlap(self):
        # baseline 7 ± 1 = [6, 8]; current 6.5 ± 1 = [5.5, 7.5]; overlap on [6, 7.5]
        assert _compare.classify_stdev_overlap(7.0, 1.0, 6.5, 1.0) == "noise"

    @allure.story("Auto-compare")
    @allure.title("noise when current and baseline share the same mean regardless of stdev")
    def test_equal_means_is_noise(self):
        assert _compare.classify_stdev_overlap(7.0, 0.5, 7.0, 0.5) == "noise"

    @allure.story("Auto-compare")
    @allure.title("stdev=0 collapses to strict mean comparison (regression / improvement / equal)")
    def test_zero_stdev_collapses_to_mean(self):
        zero = float(0)
        assert _compare.classify_stdev_overlap(8.0, zero, 5.0, zero) == "regression"
        assert _compare.classify_stdev_overlap(5.0, zero, 8.0, zero) == "improvement"
        assert _compare.classify_stdev_overlap(7.0, zero, 7.0, zero) == "noise"

    @allure.story("Auto-compare")
    @allure.title("larger sigma_multiplier widens the bands, turning a previous regression into noise")
    def test_sigma_multiplier_widens_band(self):
        # baseline 7 ± 1 = [6, 8]; current 5 ± 1 = [4, 6] — touching at 6 → noise at k=1
        assert _compare.classify_stdev_overlap(7.0, 1.0, 5.0, 1.0) == "noise"
        # k=2: baseline [5, 9], current [3, 7] — still overlap → noise
        assert _compare.classify_stdev_overlap(7.0, 1.0, 5.0, 1.0, sigma_multiplier=2.0) == "noise"
        # k=0.5: baseline [6.5, 7.5], current [4.5, 5.5] — 5.5 < 6.5 → regression
        assert _compare.classify_stdev_overlap(7.0, 1.0, 5.0, 1.0, sigma_multiplier=0.5) == "regression"


def _write_aggregate_pr_comment(directory: Path, scenario_id: str, payload: dict) -> None:
    path = directory / "{0}_aggregate.json".format(scenario_id)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _write_iteration(directory: Path, scenario_id: str, narration: str) -> None:
    payload = {
        "scenario_id": scenario_id,
        "iteration": 0,
        "captured_turns": [{"index": 0, "player_action": "look", "narration": narration}],
    }
    (directory / "{0}_iter0.json".format(scenario_id)).write_text(json.dumps(payload), encoding="utf-8")


def _verdict(
    scenario_id: str, classification: _auto_compare.VerdictClassification, *, base: float = 8.0, cur: float = 8.0
) -> _auto_compare.Verdict:
    return _auto_compare.Verdict(
        scenario_id=scenario_id,
        classification=classification,
        baseline_mean=base,
        current_mean=cur,
        delta_vs_noise_floor=cur - base,
    )


@allure.story("PR comment")
class TestHeadlineBadge:
    @allure.title("a regression anywhere flips the badge to red")
    def test_regression_wins(self):
        verdicts = [_verdict("a", "noise"), _verdict("b", "regression")]

        assert "🔴 Regression detected" in _pr_comment.format_headline(verdicts)

    @allure.title("all-noise scenarios read as no regression")
    def test_clean(self):
        assert "✅ No regression" in _pr_comment.format_headline([_verdict("a", "noise")])

    @allure.title("improvement without regression reads as improvement")
    def test_improvement(self):
        verdicts = [_verdict("a", "noise"), _verdict("b", "improvement")]

        assert "🟢 Improvement" in _pr_comment.format_headline(verdicts)

    @allure.title("only unpinned scenarios read as no pinned baselines")
    def test_no_baseline(self):
        assert "⚪ No pinned baselines yet" in _pr_comment.format_headline([_verdict("a", "no_baseline")])

    @allure.title("no scenarios at all reads as no results")
    def test_empty(self):
        assert "⚪ No results produced" in _pr_comment.format_headline([])


@allure.story("PR comment")
class TestSummaryTable:
    @allure.title("a pinned scenario renders mean transition, noise-floor delta, and verdict marker")
    def test_pinned_row(self):
        summary = _pr_comment_tables.ScenarioSummary(verdict=_verdict("marcus", "noise", base=8.5, cur=8.4), bayes=None)

        table = _pr_comment_tables.format_summary_table([summary])

        assert "| marcus | 8.50 → 8.40 | -0.10σ | — | ✅ noise |" in table

    @allure.title("an unpinned scenario blanks the baseline mean and floor cells")
    def test_no_baseline_row(self):
        summary = _pr_comment_tables.ScenarioSummary(
            verdict=_verdict("orphan", "no_baseline", base=float(0), cur=9.0), bayes=None
        )

        table = _pr_comment_tables.format_summary_table([summary])

        assert "| orphan | — → 9.00 | — | — | ⚪ no baseline |" in table

    @allure.title("an empty summary degrades to a placeholder")
    def test_empty(self):
        assert "_No scenarios scored" in _pr_comment_tables.format_summary_table([])


@allure.story("PR comment")
class TestPortfolioLine:
    @allure.title("no portfolio degrades to a placeholder")
    def test_none(self):
        assert "_No pinned baselines to pool" in _pr_comment.format_portfolio(None)


@allure.story("PR comment")
class TestElementsSection:
    @allure.title("a notable per-element move surfaces in the collapsible section")
    def test_notable_element_listed(self):
        baseline = _aggregate_dict(
            scenario_id="s1",
            mean=10.0,
            iterations=3,
            total=10,
            rates=[_rate("persona", passes=3, iterations=3)],
        )
        current = _aggregate_dict(
            scenario_id="s1",
            mean=6.0,
            iterations=1,
            total=10,
            rates=[_rate("persona", passes=0, iterations=1)],
        )
        bayes = verdict_for_scenario(baseline, current, noise_floor_stdev=0.5)
        summary = _pr_comment_tables.ScenarioSummary(verdict=_verdict("s1", "regression"), bayes=bayes)

        section = _pr_comment_tables.format_elements_section([summary])

        assert "<details><summary>📊 Per-element deltas</summary>" in section
        assert "#### s1" in section
        assert "| persona |" in section

    @allure.title("no notable moves degrade to a placeholder inside the section")
    def test_no_notable(self):
        section = _pr_comment_tables.format_elements_section([])

        assert "_No notable per-element movements" in section


@allure.story("PR comment")
class TestPrCommentCommand:
    @allure.title("command renders headline, table, portfolio, and narration against a pinned baseline")
    def test_full_comment(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path / "baselines")
        (tmp_path / "baselines").mkdir()
        results = tmp_path / "results"
        results.mkdir()
        _pin_baseline("marcus", mean=8.0, noise=1.0, rates=[])
        _write_aggregate_pr_comment(
            results, "marcus", _aggregate_dict(scenario_id="marcus", mean=8.0, iterations=1, total=10, rates=[])
        )
        _write_iteration(results, "marcus", "fresh prose")

        exit_code = _pr_comment.pr_comment_command(
            argparse.Namespace(results=str(results), previous="", rope=None),
        )

        out = capsys.readouterr().out
        assert exit_code == 0
        assert "## 🎭 Benchmark comparison" in out
        assert "| marcus |" in out
        assert "**Portfolio (1 scenarios):**" in out
        assert "## 📖 Narration diff" in out
        assert "❓ How to read this" in out

    @allure.title("an unpinned scenario yields the no-baseline badge and blanked cells")
    def test_unpinned_scenario(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path / "baselines")
        results = tmp_path / "results"
        results.mkdir()
        _write_aggregate_pr_comment(
            results, "orphan", _aggregate_dict(scenario_id="orphan", mean=9.0, iterations=1, total=10, rates=[])
        )

        exit_code = _pr_comment.pr_comment_command(
            argparse.Namespace(results=str(results), previous="", rope=None),
        )

        out = capsys.readouterr().out
        assert exit_code == 0
        assert "⚪ No pinned baselines yet" in out
        assert "| orphan | — → 9.00 | — | — | ⚪ no baseline |" in out
        assert "_No pinned baselines to pool" in out

    @allure.title("a missing results directory exits 1")
    def test_missing_results_dir(self, tmp_path, capsys):
        exit_code = _pr_comment.pr_comment_command(
            argparse.Namespace(results=str(tmp_path / "nope"), previous="", rope=None),
        )

        assert exit_code == 1
        assert "Results directory not found" in capsys.readouterr().err

    @allure.title("the narration diff compares against the previous-main directory")
    def test_narration_against_previous(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path / "baselines")
        results = tmp_path / "results"
        previous = tmp_path / "prev"
        results.mkdir()
        previous.mkdir()
        _write_aggregate_pr_comment(
            results, "marcus", _aggregate_dict(scenario_id="marcus", mean=8.0, iterations=1, total=10, rates=[])
        )
        _write_iteration(results, "marcus", "new prose")
        _write_iteration(previous, "marcus", "old prose")

        exit_code = _main.main(["pr-comment", str(results), "--previous", str(previous)])

        out = capsys.readouterr().out
        assert exit_code == 0
        assert "> old prose" in out
        assert "> new prose" in out


# --- narration_diff --------------------------------------------------------
# Unit tests for the ``benchmarks narration-diff`` subcommand.


_TurnSpec = tuple[int, str, str]


def _write_iteration_narration_diff(
    directory: Path,
    name: str,
    scenario_id: str,
    turns: list[_TurnSpec],
) -> Path:
    """Persist a per-iteration archive carrying only scenario id + captured turns."""
    payload = {
        "scenario_id": scenario_id,
        "iteration": 0,
        "captured_turns": [
            {"index": index, "player_action": action, "narration": narration} for index, action, narration in turns
        ],
    }
    path = directory / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _write_aggregate_narration_diff(directory: Path, name: str, scenario_id: str) -> Path:
    """Persist an aggregate archive (carries element_pass_rates, no captured_turns)."""
    payload = {"scenario_id": scenario_id, "element_pass_rates": [], "mean_awarded": 0}
    path = directory / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


@allure.story("Narration diff")
@allure.title("build_turn_index maps scenario id to its captured turns")
def test_build_turn_index_extracts_turns(tmp_path: Path) -> None:
    _write_iteration_narration_diff(tmp_path, "a_iter0.json", "scene_a", [(0, "look", "A dim hall.")])

    index = _narration_diff.build_turn_index(tmp_path)

    assert index == {"scene_a": [_narration_diff.TurnText(index=0, player_action="look", narration="A dim hall.")]}


@allure.story("Narration diff")
@allure.title("build_turn_index keeps the first iteration seen per scenario")
def test_build_turn_index_first_iteration_wins(tmp_path: Path) -> None:
    _write_iteration_narration_diff(tmp_path, "a_iter0.json", "scene_a", [(0, "look", "first")])
    _write_iteration_narration_diff(tmp_path, "b_iter1.json", "scene_a", [(0, "look", "second")])

    index = _narration_diff.build_turn_index(tmp_path)

    assert index["scene_a"][0].narration == "first"


@allure.story("Narration diff")
@allure.title("build_turn_index skips aggregate archives")
def test_build_turn_index_skips_aggregates(tmp_path: Path) -> None:
    _write_aggregate_narration_diff(tmp_path, "scene_a_aggregate.json", "scene_a")

    assert _narration_diff.build_turn_index(tmp_path) == {}


@allure.story("Narration diff")
@allure.title("build_turn_index skips a per-iteration archive missing its scenario id")
def test_build_turn_index_skips_missing_scenario_id(tmp_path: Path) -> None:
    path = tmp_path / "broken_iter0.json"
    path.write_text(json.dumps({"captured_turns": [{"index": 0}]}), encoding="utf-8")

    assert _narration_diff.build_turn_index(tmp_path) == {}


@allure.story("Narration diff")
@allure.title("build_turn_index skips an aggregate-shaped payload with a non-aggregate name")
def test_build_turn_index_skips_unsuffixed_aggregate(tmp_path: Path) -> None:
    path = tmp_path / "scene_a_iter0.json"
    path.write_text(
        json.dumps({"scenario_id": "scene_a", "element_pass_rates": []}),
        encoding="utf-8",
    )

    assert _narration_diff.build_turn_index(tmp_path) == {}


@allure.story("Narration diff")
@allure.title("format_report flags an unchanged turn")
def test_format_report_unchanged_turn() -> None:
    turns = [_narration_diff.TurnText(index=0, player_action="look", narration="same")]

    report = _narration_diff.format_report({"scene_a": turns}, {"scene_a": turns})

    assert "_unchanged_" in report
    assert "_previous:_" not in report


@allure.story("Narration diff")
@allure.title("format_report shows previous + current blockquotes for a changed turn")
def test_format_report_changed_turn() -> None:
    previous = {"scene_a": [_narration_diff.TurnText(index=0, player_action="look", narration="old prose")]}
    current = {"scene_a": [_narration_diff.TurnText(index=0, player_action="look", narration="new prose")]}

    report = _narration_diff.format_report(previous, current)

    assert "_previous:_" in report
    assert "> old prose" in report
    assert "_current:_" in report
    assert "> new prose" in report


@allure.story("Narration diff")
@allure.title("format_report notes a new scenario absent from the baseline")
def test_format_report_new_scenario() -> None:
    previous = {"scene_a": [_narration_diff.TurnText(index=0, player_action="look", narration="x")]}
    current = {"scene_b": [_narration_diff.TurnText(index=0, player_action="move", narration="y")]}

    report = _narration_diff.format_report(previous, current)

    assert "### scene_b" in report
    assert "_New scenario — no prior version to compare._" in report


@allure.story("Narration diff")
@allure.title("format_report emits the no-baseline banner once when previous is empty")
def test_format_report_no_baseline() -> None:
    current = {"scene_a": [_narration_diff.TurnText(index=0, player_action="look", narration="y")]}

    report = _narration_diff.format_report({}, current)

    assert "_No baseline content available — first run or no prior artifact._" in report
    assert "_New scenario" not in report
    assert "_no prior turn at this index_" in report


@allure.story("Narration diff")
@allure.title("format_report notes a current turn with no prior counterpart")
def test_format_report_new_turn_index() -> None:
    previous = {"scene_a": [_narration_diff.TurnText(index=0, player_action="look", narration="x")]}
    current = {
        "scene_a": [
            _narration_diff.TurnText(index=0, player_action="look", narration="x"),
            _narration_diff.TurnText(index=1, player_action="move", narration="z"),
        ],
    }

    report = _narration_diff.format_report(previous, current)

    assert "_no prior turn at this index_" in report


@allure.story("Narration diff")
@allure.title("format_report notes a turn that exists only in the previous version")
def test_format_report_removed_turn() -> None:
    previous = {
        "scene_a": [
            _narration_diff.TurnText(index=0, player_action="look", narration="x"),
            _narration_diff.TurnText(index=1, player_action="move", narration="z"),
        ],
    }
    current = {"scene_a": [_narration_diff.TurnText(index=0, player_action="look", narration="x")]}

    report = _narration_diff.format_report(previous, current)

    assert "_turn 1 present in previous version only_" in report


@allure.story("Narration diff")
@allure.title("format_report blockquotes each line of multi-line narration")
def test_format_report_multiline_blockquote() -> None:
    previous = {"scene_a": [_narration_diff.TurnText(index=0, player_action="look", narration="line one\nline two")]}
    current = {"scene_a": [_narration_diff.TurnText(index=0, player_action="look", narration="changed")]}

    report = _narration_diff.format_report(previous, current)

    assert "> line one" in report
    assert "> line two" in report


@allure.story("Narration diff")
@allure.title("format_report separates the previous and current blockquotes with blank lines")
def test_format_report_separates_previous_and_current_blocks() -> None:
    previous = {"scene_a": [_narration_diff.TurnText(index=0, player_action="look", narration="old prose")]}
    current = {"scene_a": [_narration_diff.TurnText(index=0, player_action="look", narration="new prose")]}

    report = _narration_diff.format_report(previous, current)

    # A blank line must sit between each label and its quote, and between the
    # previous blockquote and the current label — otherwise GitHub-flavoured
    # markdown lazy-continuation merges both narrations into one blockquote.
    assert "_previous:_\n\n> old prose" in report
    assert "> old prose\n\n_current:_\n\n> new prose" in report


@allure.story("Narration diff")
@allure.title("format_report renders the empty-current placeholder")
def test_format_report_empty_current() -> None:
    report = _narration_diff.format_report({}, {})

    assert "_No current results found._" in report


@allure.story("CLI dispatch")
@allure.title("narration-diff subcommand prints the report to stdout")
def test_cli_prints_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    previous_dir = tmp_path / "prev"
    current_dir = tmp_path / "cur"
    previous_dir.mkdir()
    current_dir.mkdir()
    _write_iteration_narration_diff(previous_dir, "a_iter0.json", "scene_a", [(0, "look", "old")])
    _write_iteration_narration_diff(current_dir, "a_iter0.json", "scene_a", [(0, "look", "new")])
    captured = io.StringIO()
    monkeypatch.setattr(sys, "stdout", captured)

    exit_code = _main.main(["narration-diff", str(previous_dir), str(current_dir)])

    assert exit_code == 0
    output = captured.getvalue()
    assert "### scene_a" in output
    assert "> old" in output
    assert "> new" in output


@allure.story("CLI dispatch")
@allure.title("narration-diff degrades to a no-baseline report when previous dir is absent")
def test_cli_missing_previous_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    current_dir = tmp_path / "cur"
    current_dir.mkdir()
    _write_iteration_narration_diff(current_dir, "a_iter0.json", "scene_a", [(0, "look", "only")])
    captured = io.StringIO()
    monkeypatch.setattr(sys, "stdout", captured)

    exit_code = _main.main(["narration-diff", str(tmp_path / "missing"), str(current_dir)])

    assert exit_code == 0
    assert "_No baseline content available" in captured.getvalue()


@allure.story("CLI dispatch")
@allure.title("narration-diff exits 2 when the current path is missing")
def test_cli_missing_current_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    captured = io.StringIO()
    monkeypatch.setattr(sys, "stderr", captured)
    args = argparse.Namespace(previous=str(tmp_path), current=str(tmp_path / "no-such-dir"))

    exit_code = _narration_diff.narration_diff_command(args)

    assert exit_code == 2
    assert "Current results path not found" in captured.getvalue()
