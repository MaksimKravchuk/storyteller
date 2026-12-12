"""Benchmark comparison commands: compare, stdev classification, PR comment and narration diff."""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

import allure
import pytest

from benchmarks.cli import _auto_compare, _compare, _main, _narration_diff, _pr_comment, _pr_comment_tables
from benchmarks.harness import baselines
from benchmarks.harness.bayes._report import verdict_for_scenario
from tests._benchmark_helpers import _aggregate_dict, _aggregate_payload, _pin_baseline, _rate, _write_json

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


# --- compare_command -------------------------------------------------------
# Unit tests for the `benchmarks compare` command and its classifiers.


def _write_aggregate(path: Path, **overrides) -> None:
    """Write a synthetic aggregate JSON file using overrides over the default payload."""
    _write_json(path, _aggregate_payload(**overrides))


@allure.story("Compare command")
@allure.title("classify_range: {title}")
@pytest.mark.parametrize(
    ("title", "ranges", "expected"),
    [
        pytest.param("non-overlapping current-max < baseline-min is a regression", (6, 8, 3, 5), "regression"),
        pytest.param("non-overlapping current-min > baseline-max is an improvement", (3, 5, 6, 8), "improvement"),
        pytest.param("overlapping ranges are noise (current above)", (4, 8, 5, 9), "noise"),
        pytest.param("overlapping ranges are noise (current below)", (5, 9, 4, 8), "noise"),
        pytest.param("identical ranges are noise", (4, 8, 4, 8), "noise"),
    ],
)
def test_classify_range(title: str, ranges: tuple[int, int, int, int], expected: str) -> None:
    assert _compare.classify_range(*ranges) == expected


@allure.story("Compare command")
@allure.title("classify_pass_rate: {title}")
@pytest.mark.parametrize(
    ("title", "passes", "expected"),
    [
        pytest.param("3/3 baseline → 1/3 current is a regression (majority → minority)", (3, 3, 1, 3), "regression"),
        pytest.param("2/3 baseline → 3/3 current is noise — both sides in the majority", (2, 3, 3, 3), "noise"),
        pytest.param("1/3 baseline → 3/3 current is an improvement (minority → majority)", (1, 3, 3, 3), "improvement"),
        pytest.param("zero-iteration inputs render as - rather than claiming noise", (0, 0, 0, 0), "-"),
    ],
)
def test_classify_pass_rate(title: str, passes: tuple[int, int, int, int], expected: str) -> None:
    baseline_passes, baseline_iters, current_passes, current_iters = passes
    pair = _compare.PassRatePair(
        label="e",
        baseline_passes=baseline_passes,
        baseline_iters=baseline_iters,
        current_passes=current_passes,
        current_iters=current_iters,
    )
    assert _compare.classify_pass_rate(pair) == expected


@allure.story("Compare command")
class TestCompareCommand:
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

    @allure.title("overlapping scenario ranges render as noise in the scenario verdict")
    def test_scenario_verdict_noise_on_overlap(self, tmp_path, capsys):
        baseline = tmp_path / "baseline.json"
        current = tmp_path / "current.json"
        _write_aggregate(baseline, mean=7.0, low_high=(6, 8))
        _write_aggregate(current, mean=7.5, low_high=(7, 9))
        args = argparse.Namespace(baseline=str(baseline), current=str(current))

        _compare.compare_command(args)

        assert "noise" in capsys.readouterr().out

    @allure.title("compare_command raises FileNotFoundError when a report path does not exist")
    def test_missing_report_raises(self, tmp_path):
        args = argparse.Namespace(
            baseline=str(tmp_path / "missing.json"),
            current=str(tmp_path / "also-missing.json"),
        )

        with pytest.raises(FileNotFoundError, match="not found"):
            _compare.compare_command(args)

    @allure.title("compare_command raises ValueError with file context when a report is not valid JSON")
    def test_invalid_json_raises_with_context(self, tmp_path):
        broken = tmp_path / "broken.json"
        broken.write_text("{not valid", encoding="utf-8")
        good = tmp_path / "good.json"
        _write_aggregate(good)
        args = argparse.Namespace(baseline=str(broken), current=str(good))

        with pytest.raises(ValueError, match="not valid JSON"):
            _compare.compare_command(args)

    @allure.title("compare_command rejects per-iteration reports with a clear error")
    def test_rejects_per_iteration_report(self, tmp_path):
        per_iter = tmp_path / "per_iter.json"
        _write_json(per_iter, {"scenario_id": "x", "iteration": 0, "total_awarded": 1, "total_base": 2})
        good = tmp_path / "good.json"
        _write_aggregate(good)
        args = argparse.Namespace(baseline=str(per_iter), current=str(good))

        with pytest.raises(ValueError, match="per-iteration"):
            _compare.compare_command(args)


# --- classify_stdev --------------------------------------------------------
# Unit tests for :func:`classify_stdev_overlap` — the k-sigma overlap rule.


_ZERO = float(0)


@allure.story("Auto-compare")
@allure.title("classify_stdev_overlap: {title}")
@pytest.mark.parametrize(
    ("title", "bands", "sigma_multiplier", "expected"),
    [
        # baseline 8 ± 1 = [7, 9]; current 5 ± 1 = [4, 6]; 6 < 7 → regression
        pytest.param(
            "current's upper band strictly below baseline's lower band", (8.0, 1.0, 5.0, 1.0), 1.0, "regression"
        ),
        # baseline 5 ± 1 = [4, 6]; current 8 ± 1 = [7, 9]; 7 > 6 → improvement
        pytest.param(
            "current's lower band strictly above baseline's upper band", (5.0, 1.0, 8.0, 1.0), 1.0, "improvement"
        ),
        # baseline 7 ± 1 = [6, 8]; current 6.5 ± 1 = [5.5, 7.5]; overlap on [6, 7.5]
        pytest.param("noise when bands overlap (even partially)", (7.0, 1.0, 6.5, 1.0), 1.0, "noise"),
        pytest.param("noise when both share the same mean regardless of stdev", (7.0, 0.5, 7.0, 0.5), 1.0, "noise"),
        pytest.param("stdev=0 collapses to strict mean comparison: lower", (8.0, _ZERO, 5.0, _ZERO), 1.0, "regression"),
        pytest.param(
            "stdev=0 collapses to strict mean comparison: higher", (5.0, _ZERO, 8.0, _ZERO), 1.0, "improvement"
        ),
        pytest.param("stdev=0 collapses to strict mean comparison: equal", (7.0, _ZERO, 7.0, _ZERO), 1.0, "noise"),
        # baseline 7 ± 1 = [6, 8]; current 5 ± 1 = [4, 6] — touching at 6 → noise at k=1
        pytest.param("bands touching at k=1 are noise", (7.0, 1.0, 5.0, 1.0), 1.0, "noise"),
        # k=2: baseline [5, 9], current [3, 7] — still overlap → noise
        pytest.param("larger sigma_multiplier widens the bands into noise", (7.0, 1.0, 5.0, 1.0), 2.0, "noise"),
        # k=0.5: baseline [6.5, 7.5], current [4.5, 5.5] — 5.5 < 6.5 → regression
        pytest.param(
            "smaller sigma_multiplier narrows the bands into regression", (7.0, 1.0, 5.0, 1.0), 0.5, "regression"
        ),
    ],
)
def test_classify_stdev_overlap(
    title: str,
    bands: tuple[float, float, float, float],
    sigma_multiplier: float,
    expected: str,
) -> None:
    assert _compare.classify_stdev_overlap(*bands, sigma_multiplier=sigma_multiplier) == expected


def _write_aggregate_pr_comment(directory: Path, scenario_id: str, payload: dict) -> None:
    _write_json(directory / "{0}_aggregate.json".format(scenario_id), payload)


def _write_iteration(directory: Path, scenario_id: str, narration: str) -> None:
    payload = {
        "scenario_id": scenario_id,
        "iteration": 0,
        "captured_turns": [{"index": 0, "player_action": "look", "narration": narration}],
    }
    _write_json(directory / "{0}_iter0.json".format(scenario_id), payload)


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
@allure.title("format_headline: {title}")
@pytest.mark.parametrize(
    ("title", "classifications", "badge"),
    [
        pytest.param("a regression anywhere flips the badge to red", ("noise", "regression"), "🔴 Regression detected"),
        pytest.param("all-noise scenarios read as no regression", ("noise",), "✅ No regression"),
        pytest.param("improvement without regression reads as improvement", ("noise", "improvement"), "🟢 Improvement"),
        pytest.param(
            "only unpinned scenarios read as no pinned baselines", ("no_baseline",), "⚪ No pinned baselines yet"
        ),
        pytest.param("no scenarios at all reads as no results", (), "⚪ No results produced"),
    ],
)
def test_format_headline(title: str, classifications: tuple, badge: str) -> None:
    verdicts = [_verdict(chr(ord("a") + offset), kind) for offset, kind in enumerate(classifications)]
    assert badge in _pr_comment.format_headline(verdicts)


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
    return _write_json(directory / name, payload)


def _turns(scenario_id: str, *specs: _TurnSpec) -> dict[str, list[_narration_diff.TurnText]]:
    """Build a one-scenario turn index from ``(index, action, narration)`` specs."""
    return {
        scenario_id: [
            _narration_diff.TurnText(index=index, player_action=action, narration=narration)
            for index, action, narration in specs
        ],
    }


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
@allure.title("build_turn_index skips {title}")
@pytest.mark.parametrize(
    ("title", "name", "payload"),
    [
        pytest.param(
            "aggregate archives",
            "scene_a_aggregate.json",
            {"scenario_id": "scene_a", "element_pass_rates": [], "mean_awarded": 0},
            id="aggregate",
        ),
        pytest.param(
            "a per-iteration archive missing its scenario id",
            "broken_iter0.json",
            {"captured_turns": [{"index": 0}]},
            id="missing_scenario_id",
        ),
        pytest.param(
            "an aggregate-shaped payload with a non-aggregate name",
            "scene_a_iter0.json",
            {"scenario_id": "scene_a", "element_pass_rates": []},
            id="unsuffixed_aggregate",
        ),
    ],
)
def test_build_turn_index_skips(tmp_path: Path, title: str, name: str, payload: dict) -> None:
    _write_json(tmp_path / name, payload)

    assert _narration_diff.build_turn_index(tmp_path) == {}


_OLD = (0, "look", "old prose")
_NEW = (0, "look", "new prose")
_X = (0, "look", "x")
_Z = (1, "move", "z")


@allure.story("Narration diff")
@allure.title("format_report {title}")
@pytest.mark.parametrize(
    ("title", "previous", "current", "present", "absent"),
    [
        pytest.param(
            "flags an unchanged turn",
            _turns("scene_a", (0, "look", "same")),
            _turns("scene_a", (0, "look", "same")),
            ("_unchanged_",),
            ("_previous:_",),
            id="unchanged_turn",
        ),
        pytest.param(
            "shows previous + current blockquotes for a changed turn",
            _turns("scene_a", _OLD),
            _turns("scene_a", _NEW),
            ("_previous:_", "> old prose", "_current:_", "> new prose"),
            (),
            id="changed_turn",
        ),
        pytest.param(
            "notes a new scenario absent from the baseline",
            _turns("scene_a", _X),
            _turns("scene_b", (0, "move", "y")),
            ("### scene_b", "_New scenario — no prior version to compare._"),
            (),
            id="new_scenario",
        ),
        pytest.param(
            "emits the no-baseline banner once when previous is empty",
            {},
            _turns("scene_a", (0, "look", "y")),
            ("_No baseline content available — first run or no prior artifact._", "_no prior turn at this index_"),
            ("_New scenario",),
            id="no_baseline",
        ),
        pytest.param(
            "notes a current turn with no prior counterpart",
            _turns("scene_a", _X),
            _turns("scene_a", _X, _Z),
            ("_no prior turn at this index_",),
            (),
            id="new_turn_index",
        ),
        pytest.param(
            "notes a turn that exists only in the previous version",
            _turns("scene_a", _X, _Z),
            _turns("scene_a", _X),
            ("_turn 1 present in previous version only_",),
            (),
            id="removed_turn",
        ),
        pytest.param(
            "blockquotes each line of multi-line narration",
            _turns("scene_a", (0, "look", "line one\nline two")),
            _turns("scene_a", (0, "look", "changed")),
            ("> line one", "> line two"),
            (),
            id="multiline_blockquote",
        ),
        # A blank line must sit between each label and its quote, and between the
        # previous blockquote and the current label — otherwise GitHub-flavoured
        # markdown lazy-continuation merges both narrations into one blockquote.
        pytest.param(
            "separates the previous and current blockquotes with blank lines",
            _turns("scene_a", _OLD),
            _turns("scene_a", _NEW),
            ("_previous:_\n\n> old prose", "> old prose\n\n_current:_\n\n> new prose"),
            (),
            id="separated_blocks",
        ),
        pytest.param("renders the empty-current placeholder", {}, {}, ("_No current results found._",), (), id="empty"),
    ],
)
def test_format_report(title: str, previous: dict, current: dict, present: tuple, absent: tuple) -> None:
    report = _narration_diff.format_report(previous, current)

    for fragment in present:
        assert fragment in report
    for fragment in absent:
        assert fragment not in report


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
