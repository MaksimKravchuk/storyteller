"""Benchmark pinned baselines, pin command and auto-compare / ratchet."""

from __future__ import annotations

import argparse
import json

import allure
import pytest

from benchmarks.cli import _auto_compare, _baselines, _calibrate_io
from benchmarks.harness import baselines
from benchmarks.harness.aggregate_archive import write_aggregate
from benchmarks.harness.types import ElementPassRate, PinnedBaseline, ScenarioAggregate

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


# --- pin -------------------------------------------------------------------
# Unit tests for the ``benchmarks pin`` subcommand.


def _aggregate_payload(*, scenario_id: str = "memory_follow_up_marcus", stdev: float = 0.75) -> dict:
    return {
        "scenario_id": scenario_id,
        "scenario_label": scenario_id,
        "iterations": 3,
        "total_base": 10,
        "mean_awarded": 7.5,
        "min_awarded": 7,
        "max_awarded": 8,
        "stdev_awarded": stdev,
        "iteration_totals": [7, 7, 8],
        "element_pass_rates": [
            {
                "element_id": "e1",
                "label": "recall",
                "base_value": 3,
                "passes": 2,
                "iterations": 3,
            },
        ],
        "engine_git_sha": "deadbee1",
        "engine_models": {"director_model": "gpt-5.4-mini"},
    }


class TestPinCommand:
    @allure.story("Pin baseline")
    @allure.title("pin copies the aggregate into baselines/<scenario>.json with metadata header")
    def test_writes_baseline_file(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        aggregate_path = tmp_path / "src.json"
        aggregate_path.write_text(json.dumps(_aggregate_payload()), encoding="utf-8")
        args = argparse.Namespace(
            scenario_id="memory_follow_up_marcus",
            from_path=str(aggregate_path),
        )

        exit_code = _baselines.pin_command(args)

        assert exit_code == 0
        baseline = baselines.read_baseline("memory_follow_up_marcus")
        assert baseline is not None
        assert baseline.engine_git_sha == "deadbee1"
        assert baseline.aggregate.mean_awarded == pytest.approx(7.5)
        # When calibration is absent, noise floor defaults to the aggregate's stdev
        assert baseline.noise_floor_stdev == pytest.approx(0.75)
        assert "memory_follow_up_marcus" in baselines.list_baselines()

    @allure.story("Pin baseline")
    @allure.title("pin carries per-element k_yes / n_votes judge tallies into the baseline")
    def test_preserves_judge_tallies(self, tmp_path, monkeypatch):
        # Regression: the Bayesian per-element posterior reads k_yes / n_votes; a pin
        # path that dropped them would silently degrade to coarse iteration counts.
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        payload = _aggregate_payload()
        payload["element_pass_rates"][0]["k_yes"] = 14
        payload["element_pass_rates"][0]["n_votes"] = 18
        aggregate_path = tmp_path / "src.json"
        aggregate_path.write_text(json.dumps(payload), encoding="utf-8")
        args = argparse.Namespace(scenario_id="memory_follow_up_marcus", from_path=str(aggregate_path))

        _baselines.pin_command(args)

        baseline = baselines.read_baseline("memory_follow_up_marcus")
        assert baseline is not None
        assert baseline.aggregate.element_pass_rates[0].k_yes == 14
        assert baseline.aggregate.element_pass_rates[0].n_votes == 18

    @allure.story("Pin baseline")
    @allure.title("pin prefers the calibration file's stdev for noise_floor_stdev when present")
    def test_prefers_calibration_noise_floor(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        # Seed calibration with a deliberately different stdev
        _calibrate_io.write_calibration(
            {
                "memory_follow_up_marcus": _calibrate_io.CalibrationEntry(
                    mean=7.5,
                    stdev=1.25,
                    iterations=5,
                    engine_git_sha="deadbee1",
                    models={"director_model": "gpt-5.4-mini"},
                ),
            },
        )
        aggregate_path = tmp_path / "src.json"
        aggregate_path.write_text(json.dumps(_aggregate_payload(stdev=0.1)), encoding="utf-8")
        args = argparse.Namespace(
            scenario_id="memory_follow_up_marcus",
            from_path=str(aggregate_path),
        )

        _baselines.pin_command(args)

        baseline = baselines.read_baseline("memory_follow_up_marcus")
        assert baseline is not None
        # Calibration's 1.25 wins over aggregate's 0.1
        assert baseline.noise_floor_stdev == pytest.approx(1.25)

    @allure.story("Pin baseline")
    @allure.title("pin rejects an aggregate whose scenario_id does not match the target")
    def test_rejects_scenario_mismatch(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        aggregate_path = tmp_path / "src.json"
        aggregate_path.write_text(json.dumps(_aggregate_payload(scenario_id="other_scenario")), encoding="utf-8")
        args = argparse.Namespace(scenario_id="memory_follow_up_marcus", from_path=str(aggregate_path))

        with pytest.raises(ValueError, match="does not match"):
            _baselines.pin_command(args)

    @allure.story("Pin baseline")
    @allure.title("pin raises FileNotFoundError when the aggregate path does not exist")
    def test_missing_source_raises(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        args = argparse.Namespace(scenario_id="x", from_path=str(tmp_path / "missing.json"))

        with pytest.raises(FileNotFoundError, match="Aggregate not found"):
            _baselines.pin_command(args)

    @allure.story("Pin baseline")
    @allure.title("pin preserves engine_models written by the real write_aggregate pipeline")
    def test_engine_models_round_trip_from_write_aggregate(self, tmp_path, monkeypatch):
        # Consumer-seam test: pin must read engine_models from a *real* aggregate
        # JSON file produced by write_aggregate(...), not a hand-spelled payload.
        monkeypatch.setattr("benchmarks.harness.archive.results_dir", lambda: tmp_path)
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        aggregate = ScenarioAggregate(
            scenario_id="memory_follow_up_marcus",
            scenario_label="memory_follow_up_marcus",
            iterations=3,
            total_base=10,
            mean_awarded=7.5,
            min_awarded=7,
            max_awarded=8,
            element_pass_rates=[
                ElementPassRate(element_id="e1", label="recall", base_value=3, passes=2, iterations=3),
            ],
            iteration_totals=[7, 7, 8],
            stdev_awarded=0.75,
        )
        json_path, _ = write_aggregate(
            aggregate,
            "deadbee1",
            engine_models={"director_model": "gpt-5.4-mini", "narrator_model": "gpt-5.4-mini"},
        )

        args = argparse.Namespace(
            scenario_id="memory_follow_up_marcus",
            from_path=str(json_path),
        )
        _baselines.pin_command(args)

        baseline = baselines.read_baseline("memory_follow_up_marcus")
        assert baseline is not None
        assert baseline.engine_git_sha == "deadbee1"
        assert baseline.engine_models == {
            "director_model": "gpt-5.4-mini",
            "narrator_model": "gpt-5.4-mini",
        }


# --- baselines_cli ---------------------------------------------------------
# Unit tests for the ``benchmarks baselines`` subcommand.


def _seed_baseline(scenario_id: str) -> None:
    aggregate = ScenarioAggregate(
        scenario_id=scenario_id,
        scenario_label=scenario_id,
        iterations=3,
        total_base=10,
        mean_awarded=7.0,
        min_awarded=6,
        max_awarded=8,
        element_pass_rates=[
            ElementPassRate(element_id="e1", label="recall", base_value=3, passes=2, iterations=3),
        ],
        iteration_totals=[6, 7, 8],
        stdev_awarded=0.8,
    )
    baselines.write_baseline(
        PinnedBaseline(
            aggregate=aggregate,
            baselined_at="2026-05-25T12:00:00+00:00",
            engine_git_sha="deadbee1",
            engine_models={},
            iterations=3,
            noise_floor_stdev=0.5,
        ),
    )


class TestBaselinesListCommand:
    @allure.story("Inspect baselines")
    @allure.title("baselines list prints one scenario id per pinned baseline")
    def test_list_prints_each_scenario(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        _seed_baseline("memory_follow_up_marcus")
        _seed_baseline("narrator_prose_quiet_exploration")

        exit_code = _baselines.baselines_command(argparse.Namespace(baselines_action="list"))
        out = capsys.readouterr().out

        assert exit_code == 0
        assert "memory_follow_up_marcus" in out
        assert "narrator_prose_quiet_exploration" in out

    @allure.story("Inspect baselines")
    @allure.title("baselines list reports a sentinel when nothing is pinned")
    def test_list_empty_sentinel(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)

        exit_code = _baselines.baselines_command(argparse.Namespace(baselines_action="list"))
        out = capsys.readouterr().out

        assert exit_code == 0
        assert "no baselines pinned" in out

    @allure.story("Inspect baselines")
    @allure.title("baselines rejects an unknown action with exit code 2")
    def test_unknown_action_exit_2(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)

        exit_code = _baselines.baselines_command(argparse.Namespace(baselines_action="bogus"))
        err = capsys.readouterr().err

        assert exit_code == 2
        assert "Unknown baselines action" in err


# --- baselines -------------------------------------------------------------
# Unit tests for the pinned-baseline reader/writer.


def _aggregate(scenario_id: str = "s1") -> ScenarioAggregate:
    return ScenarioAggregate(
        scenario_id=scenario_id,
        scenario_label=scenario_id,
        iterations=3,
        total_base=10,
        mean_awarded=7.0,
        min_awarded=6,
        max_awarded=8,
        element_pass_rates=[
            ElementPassRate(element_id="e1", label="recall", base_value=3, passes=2, iterations=3),
        ],
        iteration_totals=[6, 7, 8],
        stdev_awarded=0.81,
    )


def _baseline(scenario_id: str = "s1", *, noise_floor_stdev: float = 0.5) -> PinnedBaseline:
    return PinnedBaseline(
        aggregate=_aggregate(scenario_id),
        baselined_at="2026-05-25T12:00:00+00:00",
        engine_git_sha="deadbee1",
        engine_models={"director_model": "gpt-5.4-mini"},
        iterations=3,
        noise_floor_stdev=noise_floor_stdev,
    )


class TestBaselinesRoundTrip:
    @allure.story("Pinned baselines")
    @allure.title("write_baseline + read_baseline preserves every field including stdev")
    def test_round_trip_preserves_fields(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)

        path = baselines.write_baseline(_baseline())
        loaded = baselines.read_baseline("s1")

        assert path == tmp_path / "s1.json"
        assert loaded is not None
        assert loaded.engine_git_sha == "deadbee1"
        assert loaded.noise_floor_stdev == pytest.approx(0.5)
        assert loaded.aggregate.scenario_id == "s1"
        assert loaded.aggregate.stdev_awarded == pytest.approx(0.81)
        assert loaded.aggregate.element_pass_rates[0].label == "recall"
        assert loaded.engine_models == {"director_model": "gpt-5.4-mini"}

    @allure.story("Pinned baselines")
    @allure.title("read_baseline returns None when no baseline has been pinned for the scenario")
    def test_read_missing_returns_none(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)

        assert baselines.read_baseline("never_pinned") is None

    @allure.story("Pinned baselines")
    @allure.title("list_baselines enumerates only scenarios with a .json file, sorted")
    def test_list_sorted(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)

        baselines.write_baseline(_baseline("zeta"))
        baselines.write_baseline(_baseline("alpha"))
        baselines.write_baseline(_baseline("mu"))

        assert baselines.list_baselines() == ["alpha", "mu", "zeta"]

    @allure.story("Pinned baselines")
    @allure.title("baseline_path uses the canonical <scenario>.json layout")
    def test_baseline_path_layout(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)

        assert baselines.baseline_path("my_scenario") == tmp_path / "my_scenario.json"

    @allure.story("Pinned baselines")
    @allure.title("baselines_dir creates and returns the package-level baselines directory")
    def test_baselines_dir_is_under_package(self):
        directory = baselines.baselines_dir()

        assert directory.is_dir()
        assert directory.name == "baselines"
        # parent.parent of this module's __file__ is `benchmarks/`; so the dir lives there.
        assert directory.parent.name == "benchmarks"

    @allure.story("Pinned baselines")
    @allure.title("write_baseline stamps the metadata header at top level (not nested in aggregate)")
    def test_metadata_header_is_top_level(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)

        path = baselines.write_baseline(_baseline(noise_floor_stdev=1.25))
        payload = json.loads(path.read_text(encoding="utf-8"))

        assert set(payload) >= {
            "baselined_at",
            "engine_git_sha",
            "engine_models",
            "iterations",
            "noise_floor_stdev",
            "aggregate",
        }
        assert payload["noise_floor_stdev"] == pytest.approx(1.25)
        # noise_floor_stdev belongs to the baseline, not the aggregate
        assert "noise_floor_stdev" not in payload["aggregate"]


# --- auto_compare ----------------------------------------------------------
# Unit tests for the auto-compare verdict + ratchet predicate.


def _aggregate_auto_compare(
    *,
    scenario_id: str = "s1",
    iterations: int = 3,
    mean: float = 7.0,
    stdev: float = 0.5,
) -> ScenarioAggregate:
    centre = int(round(mean))
    low = centre - 1
    high = centre + 1
    return ScenarioAggregate(
        scenario_id=scenario_id,
        scenario_label=scenario_id,
        iterations=iterations,
        total_base=10,
        mean_awarded=mean,
        min_awarded=low,
        max_awarded=high,
        element_pass_rates=[],
        iteration_totals=[low, centre, high],
        stdev_awarded=stdev,
    )


def _baseline_auto_compare(
    *,
    scenario_id: str = "s1",
    mean: float = 7.0,
    stdev: float = 0.5,
    noise_floor_stdev: float = 0.5,
    iterations: int = 3,
) -> PinnedBaseline:
    return PinnedBaseline(
        aggregate=_aggregate_auto_compare(scenario_id=scenario_id, mean=mean, stdev=stdev, iterations=iterations),
        baselined_at="2026-05-25T12:00:00+00:00",
        engine_git_sha="deadbee1",
        engine_models={"director_model": "gpt-5.4-mini"},
        iterations=iterations,
        noise_floor_stdev=noise_floor_stdev,
    )


class TestEvaluate:
    @allure.story("Auto-compare")
    @allure.title("evaluate returns no_baseline when nothing is pinned for the scenario")
    def test_no_baseline(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)

        verdicts = _auto_compare.evaluate([_aggregate_auto_compare(scenario_id="unknown")])

        assert len(verdicts) == 1
        assert verdicts[0].classification == "no_baseline"
        assert verdicts[0].scenario_id == "unknown"
        assert not _auto_compare.any_regression(verdicts)

    @allure.story("Auto-compare")
    @allure.title("evaluate flags regression when stdev bands do not overlap (N>=3)")
    def test_regression_stdev_band(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        baselines.write_baseline(_baseline_auto_compare(mean=8.0, stdev=0.3))

        current = _aggregate_auto_compare(mean=5.0, stdev=0.3)
        verdicts = _auto_compare.evaluate([current])

        assert verdicts[0].classification == "regression"
        assert _auto_compare.any_regression(verdicts)

    @allure.story("Auto-compare")
    @allure.title("evaluate reports improvement on a clean upward shift")
    def test_improvement(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        baselines.write_baseline(_baseline_auto_compare(mean=5.0, stdev=0.3))

        verdicts = _auto_compare.evaluate([_aggregate_auto_compare(mean=8.0, stdev=0.3)])

        assert verdicts[0].classification == "improvement"
        assert not _auto_compare.any_regression(verdicts)

    @allure.story("Auto-compare")
    @allure.title("evaluate returns noise when bands overlap")
    def test_noise_overlap(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        baselines.write_baseline(_baseline_auto_compare(mean=7.0, stdev=0.5))

        verdicts = _auto_compare.evaluate([_aggregate_auto_compare(mean=7.2, stdev=0.5)])

        assert verdicts[0].classification == "noise"

    @allure.story("Auto-compare")
    @allure.title("evaluate falls back to range classification when iterations < 3")
    def test_range_fallback_for_small_samples(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        # 2-iteration baseline + 2-iteration current — uses classify_range, not stdev
        baselines.write_baseline(_baseline_auto_compare(mean=8.0, stdev=float(0), iterations=2))

        current = ScenarioAggregate(
            scenario_id="s1",
            scenario_label="s1",
            iterations=2,
            total_base=10,
            mean_awarded=4.0,
            min_awarded=3,
            max_awarded=5,
            element_pass_rates=[],
            iteration_totals=[3, 5],
            stdev_awarded=1.0,
        )

        verdicts = _auto_compare.evaluate([current])

        # baseline range from helper = [7, 9]; current [3, 5] → regression by range
        assert verdicts[0].classification == "regression"

    @allure.story("Auto-compare")
    @allure.title("evaluate computes delta_vs_noise_floor against baseline noise_floor_stdev")
    def test_delta_vs_noise_floor(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        baselines.write_baseline(_baseline_auto_compare(mean=5.0, stdev=0.3, noise_floor_stdev=0.5))

        verdict = _auto_compare.evaluate([_aggregate_auto_compare(mean=7.0, stdev=0.3)])[0]

        # delta = 7 - 5 = 2; 2 / 0.5 = 4.0
        assert verdict.delta_vs_noise_floor == pytest.approx(4.0)

    @allure.story("Auto-compare")
    @allure.title("evaluate yields delta=0 when noise_floor_stdev is zero (avoids div-by-zero)")
    def test_delta_zero_when_noise_floor_zero(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        baselines.write_baseline(_baseline_auto_compare(mean=5.0, stdev=0.3, noise_floor_stdev=float(0)))

        verdict = _auto_compare.evaluate([_aggregate_auto_compare(mean=7.0, stdev=0.3)])[0]

        assert verdict.delta_vs_noise_floor == pytest.approx(float(0))


class TestAnyRegression:
    @allure.story("Auto-compare")
    @allure.title("any_regression is True when at least one verdict regresses")
    def test_true_on_any_regression(self):
        good = _auto_compare.Verdict("s1", "noise", 7.0, 7.0, float(0))
        bad = _auto_compare.Verdict("s2", "regression", 8.0, 5.0, -6.0)
        assert _auto_compare.any_regression([good, bad])

    @allure.story("Auto-compare")
    @allure.title("any_regression is False on no_baseline / noise / improvement only")
    def test_false_without_regression(self):
        verdicts = [
            _auto_compare.Verdict("s1", "no_baseline", float(0), 7.0, float(0)),
            _auto_compare.Verdict("s2", "noise", 7.0, 7.0, float(0)),
            _auto_compare.Verdict("s3", "improvement", 5.0, 7.0, 4.0),
        ]
        assert not _auto_compare.any_regression(verdicts)


class TestShouldRatchet:
    @allure.story("Auto-compare")
    @allure.title("should_ratchet is True when improvement delta strictly exceeds 2 * noise_floor_stdev")
    def test_ratchet_above_threshold(self):
        baseline = _baseline_auto_compare(mean=5.0, stdev=0.3, noise_floor_stdev=0.5)
        current = _aggregate_auto_compare(mean=7.0, stdev=0.3)  # delta = 2.0, 2 * 0.5 = 1.0; 2.0 > 1.0
        verdict = _auto_compare.Verdict("s1", "improvement", 5.0, 7.0, 4.0)

        assert _auto_compare.should_ratchet(verdict, baseline, current)

    @allure.story("Auto-compare")
    @allure.title("should_ratchet is False when delta is exactly at 2 * noise_floor_stdev (strict >)")
    def test_ratchet_at_threshold_is_false(self):
        baseline = _baseline_auto_compare(mean=5.0, stdev=0.3, noise_floor_stdev=0.5)
        current = _aggregate_auto_compare(mean=6.0, stdev=0.3)  # delta = 1.0 == 2 * 0.5
        verdict = _auto_compare.Verdict("s1", "improvement", 5.0, 6.0, 2.0)

        assert not _auto_compare.should_ratchet(verdict, baseline, current)

    @allure.story("Auto-compare")
    @allure.title("should_ratchet is False when the verdict is not improvement")
    def test_ratchet_requires_improvement_verdict(self):
        baseline = _baseline_auto_compare(mean=5.0, stdev=0.3, noise_floor_stdev=0.5)
        current = _aggregate_auto_compare(mean=10.0, stdev=0.3)
        for classification in ("regression", "noise", "no_baseline"):
            verdict = _auto_compare.Verdict("s1", classification, 5.0, 10.0, 10.0)
            assert not _auto_compare.should_ratchet(verdict, baseline, current)

    @allure.story("Auto-compare")
    @allure.title("should_ratchet is False when noise_floor_stdev is zero (no calibration)")
    def test_ratchet_blocked_on_zero_noise_floor(self):
        baseline = _baseline_auto_compare(mean=5.0, stdev=0.3, noise_floor_stdev=float(0))
        current = _aggregate_auto_compare(mean=10.0, stdev=0.3)
        verdict = _auto_compare.Verdict("s1", "improvement", 5.0, 10.0, float(0))

        assert not _auto_compare.should_ratchet(verdict, baseline, current)


# --- run_auto_compare ------------------------------------------------------
# Integration tests for the auto-compare seam wired into ``benchmarks run``.
#
# These tests construct synthetic aggregates (no LLM calls) and drive the
# ``auto_compare_exit_code`` + ``_maybe_ratchet`` helpers directly, plus assert
# the ``--no-compare`` short-circuit.


def _aggregate_run_auto_compare(scenario_id: str = "s1", *, mean: float = 7.0, stdev: float = 0.5) -> ScenarioAggregate:
    return ScenarioAggregate(
        scenario_id=scenario_id,
        scenario_label=scenario_id,
        iterations=3,
        total_base=10,
        mean_awarded=mean,
        min_awarded=int(mean) - 1,
        max_awarded=int(mean) + 1,
        element_pass_rates=[
            ElementPassRate(element_id="e1", label="recall", base_value=3, passes=2, iterations=3),
        ],
        iteration_totals=[int(mean) - 1, int(mean), int(mean) + 1],
        stdev_awarded=stdev,
    )


def _baseline_run_auto_compare(
    scenario_id: str = "s1", *, mean: float = 8.0, stdev: float = 0.3, noise_floor_stdev: float = 0.3
) -> PinnedBaseline:
    return PinnedBaseline(
        aggregate=_aggregate_run_auto_compare(scenario_id, mean=mean, stdev=stdev),
        baselined_at="2026-05-25T12:00:00+00:00",
        engine_git_sha="deadbee1",
        engine_models={"director_model": "gpt-5.4-mini"},
        iterations=3,
        noise_floor_stdev=noise_floor_stdev,
    )


def _args(*, no_compare: bool = False, update_baselines_on_improvement: bool = False) -> argparse.Namespace:
    return argparse.Namespace(
        no_compare=no_compare,
        update_baselines_on_improvement=update_baselines_on_improvement,
    )


class TestAutoCompareExit:
    @allure.story("Auto-compare on run")
    @allure.title("auto-compare returns 1 when a regression is detected against a pinned baseline")
    def test_regression_returns_1(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        baselines.write_baseline(_baseline_run_auto_compare(mean=8.0, stdev=0.3))

        exit_code = _auto_compare.auto_compare_exit_code(_args(), [_aggregate_run_auto_compare(mean=5.0, stdev=0.3)])
        out = capsys.readouterr().out

        assert exit_code == 1
        assert "regression" in out

    @allure.story("Auto-compare on run")
    @allure.title("auto-compare returns 0 on noise / improvement / no_baseline")
    def test_non_regression_returns_0(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        baselines.write_baseline(_baseline_run_auto_compare(mean=5.0, stdev=0.3))

        # improvement
        assert _auto_compare.auto_compare_exit_code(_args(), [_aggregate_run_auto_compare(mean=8.0, stdev=0.3)]) == 0
        # noise
        assert _auto_compare.auto_compare_exit_code(_args(), [_aggregate_run_auto_compare(mean=5.1, stdev=0.5)]) == 0
        # no_baseline
        assert _auto_compare.auto_compare_exit_code(_args(), [_aggregate_run_auto_compare(scenario_id="unmapped")]) == 0


class TestMaybeRatchet:
    @allure.story("Auto-compare on run")
    @allure.title("--update-baselines-on-improvement ratchets when delta > 2 * noise_floor_stdev")
    def test_ratchet_above_threshold(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        baselines.write_baseline(_baseline_run_auto_compare(mean=5.0, stdev=0.3, noise_floor_stdev=0.5))

        current = _aggregate_run_auto_compare(mean=7.0, stdev=0.3)  # delta = 2.0 > 2 * 0.5 = 1.0
        _auto_compare.auto_compare_exit_code(_args(update_baselines_on_improvement=True), [current])
        out = capsys.readouterr().out

        assert "ratcheted" in out
        loaded = baselines.read_baseline("s1")
        assert loaded is not None
        assert loaded.aggregate.mean_awarded == pytest.approx(7.0)
        # noise_floor_stdev must be preserved across the ratchet
        assert loaded.noise_floor_stdev == pytest.approx(0.5)

    @allure.story("Auto-compare on run")
    @allure.title("--update-baselines-on-improvement does NOT ratchet at-or-below threshold")
    def test_no_ratchet_below_threshold(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        baselines.write_baseline(_baseline_run_auto_compare(mean=5.0, stdev=0.3, noise_floor_stdev=0.5))

        # delta = 1.0 == 2 * 0.5 — strict greater-than is required, so no ratchet
        current = _aggregate_run_auto_compare(mean=6.0, stdev=0.3)
        _auto_compare.auto_compare_exit_code(_args(update_baselines_on_improvement=True), [current])

        loaded = baselines.read_baseline("s1")
        assert loaded is not None
        assert loaded.aggregate.mean_awarded == pytest.approx(5.0)
        assert "ratcheted" not in capsys.readouterr().out

    @allure.story("Auto-compare on run")
    @allure.title("ratchet is silent when --update-baselines-on-improvement is absent")
    def test_no_ratchet_without_flag(self, tmp_path, monkeypatch):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path)
        baselines.write_baseline(_baseline_run_auto_compare(mean=5.0, stdev=0.3, noise_floor_stdev=0.5))

        current = _aggregate_run_auto_compare(mean=7.0, stdev=0.3)  # delta exceeds threshold
        _auto_compare.auto_compare_exit_code(_args(update_baselines_on_improvement=False), [current])

        loaded = baselines.read_baseline("s1")
        assert loaded is not None
        # Without the flag the baseline must stay at the original 5.0
        assert loaded.aggregate.mean_awarded == pytest.approx(5.0)


class TestAggregateJsonHasStdev:
    @allure.story("Aggregates")
    @allure.title("stdev_awarded surfaces in the aggregate JSON archive payload")
    def test_archive_contains_stdev(self, tmp_path, monkeypatch):

        monkeypatch.setattr(
            "benchmarks.harness.archive.results_dir",
            lambda: tmp_path,
        )
        aggregate = _aggregate_run_auto_compare(mean=7.0, stdev=0.81)

        json_path, _ = write_aggregate(aggregate, "deadbee1")
        payload = json.loads(json_path.read_text(encoding="utf-8"))

        assert payload["stdev_awarded"] == pytest.approx(0.81)
