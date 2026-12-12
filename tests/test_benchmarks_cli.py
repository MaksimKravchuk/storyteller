"""Benchmark CLI argument parsing, run isolation, log scrubbing and aggregate finalisation."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from collections.abc import Iterator
from types import SimpleNamespace

import allure
import pytest
from loguru import logger

from benchmarks.cli import _args, _main, _run, _summary
from benchmarks.harness.types import ScenarioReport

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


# --- args ------------------------------------------------------------------
# Unit tests for benchmark CLI argument parsing and judge-override parsing.


class TestParseJudgeOverrides:
    @allure.story("CLI parsing")
    @allure.title("_parse_judge_overrides returns None for empty input so the default roster is used")
    def test_empty_returns_none(self):
        assert _run._parse_judge_overrides(None) is None
        assert _run._parse_judge_overrides("") is None

    @allure.story("CLI parsing")
    @allure.title("_parse_judge_overrides splits on commas and strips per-entry whitespace")
    def test_splits_and_strips(self):
        assert _run._parse_judge_overrides("opus, gpt-x ,haiku") == ["opus", "gpt-x", "haiku"]

    @allure.story("CLI parsing")
    @allure.title("_parse_judge_overrides drops empty entries so stray commas do not produce blank aliases")
    def test_drops_empty_entries(self):
        assert _run._parse_judge_overrides("opus,,haiku,") == ["opus", "haiku"]


class TestRunArgs:
    @allure.story("CLI parsing")
    @allure.title("run defaults to 3 iterations when --iterations is not given")
    def test_default_iterations_is_three(self):
        args = _args.parse_args(["run"])
        assert args.iterations == 3

    @allure.story("CLI parsing")
    @allure.title("--iterations rejects zero and negative counts at the argparse layer")
    def test_iterations_rejects_non_positive(self):
        with pytest.raises(SystemExit):
            _args.parse_args(["run", "--iterations", "0"])
        with pytest.raises(SystemExit):
            _args.parse_args(["run", "--iterations", "-3"])

    @allure.story("CLI parsing")
    @allure.title("run defaults --no-compare and --update-baselines-on-improvement to False")
    def test_compare_flags_default_false(self):
        args = _args.parse_args(["run"])
        assert args.no_compare is False
        assert args.update_baselines_on_improvement is False

    @allure.story("CLI parsing")
    @allure.title("--no-compare and --update-baselines-on-improvement flip to True when passed")
    def test_compare_flags_flip(self):
        args = _args.parse_args(["run", "--no-compare", "--update-baselines-on-improvement"])
        assert args.no_compare is True
        assert args.update_baselines_on_improvement is True


class TestPinAndBaselinesArgs:
    @allure.story("CLI parsing")
    @allure.title("pin requires a scenario_id positional and a --from path")
    def test_pin_args(self):
        args = _args.parse_args(["pin", "memory_follow_up_marcus", "--from", "/tmp/agg.json"])
        assert args.command == "pin"
        assert args.scenario_id == "memory_follow_up_marcus"
        assert args.from_path == "/tmp/agg.json"

    @allure.story("CLI parsing")
    @allure.title("baselines list is recognised as a nested subcommand")
    def test_baselines_list(self):
        args = _args.parse_args(["baselines", "list"])
        assert args.command == "baselines"
        assert args.baselines_action == "list"

    @allure.story("CLI parsing")
    @allure.title("calibrate defaults --iterations to 5 (vs run's 3) so noise estimates are stable")
    def test_calibrate_default_iterations(self):
        args = _args.parse_args(["calibrate"])
        assert args.command == "calibrate"
        assert args.iterations == 5


# --- cli_logging -----------------------------------------------------------
# The benchmark CLI must not render frame-local secrets into tracebacks (public CI logs).


_SECRET = "sk-proj-{0}".format("C" * 40)

_COMMAND = "leaky"


def _fail_with_secret_local(api_key: str) -> None:
    raise ValueError("boom")


def _leaky_command(_args: argparse.Namespace) -> int:
    try:
        _fail_with_secret_local(_SECRET)
    except ValueError:
        logger.opt(exception=True).error("request failed")
    return 0


@pytest.fixture
def leaky_cli(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(_main, "parse_args", lambda _argv: argparse.Namespace(command=_COMMAND))
    monkeypatch.setattr(_main, "SYNC_COMMANDS", {_COMMAND: _leaky_command})
    yield
    logger.remove()
    logger.add(sys.stderr)


@allure.story("Traceback secret safety")
@allure.title("The benchmark CLI logs the exception without the secret frame-local")
def test_cli_traceback_hides_secret_local(leaky_cli: None, capsys: pytest.CaptureFixture[str]) -> None:
    assert _main.main([]) == 0
    captured = capsys.readouterr().err
    assert "boom" in captured
    assert _SECRET not in captured


# --- run_isolation ---------------------------------------------------------
# Regression: one failing scenario must not abort the whole ``run`` batch.
#
# A scripted turn can legitimately produce no narration (the Director short-circuits
# with a clarification question, bypassing the Narrator), which makes the harness
# raise ``IndexError: Narrator capture buffer is empty``. Before this guard that
# exception aborted the entire multi-scenario run — and on ``main`` it took down the
# ``benchmark-baseline`` workflow, leaving the PR gate serving a stale artifact.
#
# A second regression guarded here: a crashed scenario must not suppress the
# ``[auto-compare]`` verdict lines for the scenarios that *did* produce aggregates
# (the PR gate greps those lines for its Score verdict section).


@dataclasses.dataclass
class _FakeScenario:
    id: str


@dataclasses.dataclass
class _FakeReport:
    total_awarded: int = 5
    total_base: int = 10


class _FinaliseRecorder:
    """Module-level stand-in for ``finalise_aggregates`` that records its input."""

    def __init__(self) -> None:
        self.reports: list = []

    def __call__(self, reports, sha):
        self.reports = list(reports)
        return ["AGG"]


class _AutoCompareRecorder:
    """Stand-in for ``auto_compare_exit_code`` that records whether it ran."""

    def __init__(self) -> None:
        self.aggregates = None

    def __call__(self, args, aggregates):
        self.aggregates = aggregates
        return 0


async def _fake_run_scenario_once(scenario, *, options):
    """Raise for the ``bad`` scenario, succeed for everything else."""
    if scenario.id == "bad_scenario":
        raise IndexError("Narrator capture buffer is empty")
    return _FakeReport()


def _run_args(*, no_compare: bool) -> argparse.Namespace:
    return argparse.Namespace(no_compare=no_compare, update_baselines_on_improvement=False)


@pytest.fixture
def patched_run(monkeypatch):
    """Wire ``run_command`` to two scenarios — one raising, one succeeding."""
    jobs = [(_FakeScenario(id="bad_scenario"), 0), (_FakeScenario(id="good_scenario"), 0)]
    ctx = _run.RunContext(cfg=object(), overrides=None, sha="deadbeef", max_judges=3)
    finalise = _FinaliseRecorder()
    auto_compare = _AutoCompareRecorder()
    monkeypatch.setattr(_run, "build_context", lambda args: ctx)
    monkeypatch.setattr(_run, "expand_jobs", lambda args: jobs)
    monkeypatch.setattr(_run, "run_scenario_once", _fake_run_scenario_once)
    monkeypatch.setattr(_run, "write_report", lambda report: ("agg.json", "report.md"))
    monkeypatch.setattr(_run, "finalise_aggregates", finalise)
    monkeypatch.setattr(_run, "print_summary_table", lambda aggregates: None)
    monkeypatch.setattr(_run, "auto_compare_exit_code", auto_compare)
    return SimpleNamespace(finalise=finalise, auto_compare=auto_compare)


class TestRunScenarioIsolation:
    @allure.story("Scenario isolation")
    @allure.title("a scenario that raises is reported as FAILED but does not abort the batch")
    @pytest.mark.asyncio
    async def test_failing_scenario_does_not_abort_run(self, patched_run, capsys):
        code = await _run.run_command(_run_args(no_compare=True))

        out = capsys.readouterr().out
        assert "[bad_scenario] iter 0: FAILED" in out
        assert "Narrator capture buffer is empty" in out
        assert "[good_scenario] iter 0: 5/10" in out
        # The surviving scenario's report still reaches aggregation.
        assert len(patched_run.finalise.reports) == 1
        # --no-compare keeps its documented "always exits 0" contract (ADR-0002).
        assert code == 0

    @allure.story("Scenario isolation")
    @allure.title("a hard scenario failure surfaces as a non-zero exit in compare mode")
    @pytest.mark.asyncio
    async def test_compare_mode_signals_failure_via_exit_code(self, patched_run):
        code = await _run.run_command(_run_args(no_compare=False))

        assert code == 1

    @allure.story("Scenario isolation")
    @allure.title("auto-compare still runs for survivors even when another scenario crashed")
    @pytest.mark.asyncio
    async def test_failure_does_not_suppress_auto_compare_verdicts(self, patched_run):
        await _run.run_command(_run_args(no_compare=False))

        # Verdicts must still be emitted for the surviving aggregates despite the
        # crash — the PR gate's Score verdict section depends on this output.
        assert patched_run.auto_compare.aggregates == ["AGG"]


# --- aggregate_flow --------------------------------------------------------
# Tests for the per-scenario grouping + archival flow.


def _report(scenario_id: str, iteration: int) -> ScenarioReport:
    return ScenarioReport(
        scenario_id=scenario_id,
        scenario_label=scenario_id,
        iteration=iteration,
        total_base=5,
        total_awarded=3,
        element_scores=[],
        captured_turns=[],
        panel=[],
        skipped_panel_candidates=[],
        engine_git_sha="abcdef1",
        engine_models={},
        started_at="2026-04-20T00:00:00+00:00",
        duration_seconds=1.0,
    )


class TestFinaliseAggregates:
    @allure.story("Run orchestration")
    @allure.title("interleaved scenarios group back into per-scenario aggregates in first-seen order")
    def test_interleaved_scenarios(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr("benchmarks.harness.archive.results_dir", lambda: tmp_path)
        reports = [
            _report("s1", 0),
            _report("s2", 0),
            dataclasses.replace(_report("s1", 1), total_awarded=5),
            dataclasses.replace(_report("s2", 1), total_awarded=1),
        ]

        aggregates = _summary.finalise_aggregates(reports, sha="cafe123")

        assert [agg.scenario_id for agg in aggregates] == ["s1", "s2"]
        assert all(agg.iterations == 2 for agg in aggregates)
        out = capsys.readouterr().out
        assert out.count("aggregate over") == 2

    @allure.story("Run orchestration")
    @allure.title("empty input produces no aggregates and no output")
    def test_no_reports(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr("benchmarks.harness.archive.results_dir", lambda: tmp_path)

        aggregates = _summary.finalise_aggregates([], sha="cafe123")

        assert aggregates == []
        assert capsys.readouterr().out == ""

    @allure.story("Run orchestration")
    @allure.title("engine_models from the per-iteration reports is propagated into the aggregate JSON")
    def test_engine_models_propagated(self, tmp_path, monkeypatch):

        monkeypatch.setattr("benchmarks.harness.archive.results_dir", lambda: tmp_path)
        first = dataclasses.replace(
            _report("s1", 0),
            engine_models={"director_model": "gpt-5.4-mini", "narrator_model": "gpt-5.4-mini"},
        )
        second = dataclasses.replace(
            _report("s1", 1),
            engine_models={"director_model": "gpt-5.4-mini", "narrator_model": "gpt-5.4-mini"},
        )

        _summary.finalise_aggregates([first, second], sha="cafe123")

        json_files = sorted(tmp_path.glob("*_aggregate.json"))
        assert json_files, "expected an aggregate JSON in tmp_path"
        payload = json.loads(json_files[0].read_text(encoding="utf-8"))
        assert payload["engine_models"] == {
            "director_model": "gpt-5.4-mini",
            "narrator_model": "gpt-5.4-mini",
        }
