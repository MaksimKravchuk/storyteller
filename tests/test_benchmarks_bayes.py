"""Benchmark Bayesian comparison layer: posterior math and the bayes-report CLI."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import allure
import pytest

from benchmarks.cli import _bayes_report, _compare
from benchmarks.harness import baselines
from benchmarks.harness.bayes._posterior import (
    BetaParams,
    Sample,
    VoteCounts,
    normal_cdf,
    pool_deltas,
    scenario_delta_posterior,
)
from benchmarks.harness.bayes._report import element_inferiority, portfolio_verdict, prob_below, verdict_for_scenario
from tests._benchmark_helpers import _aggregate_dict, _pin_baseline, _rate

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


def _aggregate(*, scenario_id: str, mean: float, iterations: int, rates: list[dict] | None = None) -> dict:
    return {
        "scenario_id": scenario_id,
        "mean_awarded": mean,
        "iterations": iterations,
        "element_pass_rates": rates or [],
    }


_NEAR_CERTAIN = 0.99

_NEGLIGIBLE = 0.01

_CONFIDENT = 0.94

_HIGH = 0.9

_AMBIGUOUS = 0.75

_HALF = 0.5


class TestNormalCdf:
    @allure.story("Bayesian compare")
    @allure.title("normal_cdf matches standard-normal reference points")
    def test_reference_points(self):
        assert normal_cdf(0, 0, 1) == pytest.approx(0.5)
        assert normal_cdf(1.959963984540054, 0, 1) == pytest.approx(0.975, abs=1e-4)
        assert normal_cdf(-1.959963984540054, 0, 1) == pytest.approx(0.025, abs=1e-4)

    @allure.story("Bayesian compare")
    @allure.title("normal_cdf collapses to a step function when stdev is zero")
    def test_degenerate_stdev(self):
        assert normal_cdf(4.9, 5.0, 0) == float(0)
        assert normal_cdf(5.0, 5.0, 0) == float(1)
        assert normal_cdf(5.1, 5.0, 0) == float(1)


class TestScenarioDelta:
    @allure.story("Bayesian compare")
    @allure.title("scenario delta posterior centres on current minus baseline mean")
    def test_delta_mean(self):
        posterior = scenario_delta_posterior(
            Sample(mean=14.67, iterations=3),
            Sample(mean=14.0, iterations=1),
            noise_floor_stdev=0.94,
            rope=0.5,
        )
        assert posterior.delta_mean == pytest.approx(-0.67)
        assert posterior.delta_stdev > 0

    @allure.story("Bayesian compare")
    @allure.title("the three posterior masses sum to one")
    def test_masses_partition(self):
        posterior = scenario_delta_posterior(
            Sample(mean=10.0, iterations=3),
            Sample(mean=8.0, iterations=1),
            noise_floor_stdev=1.2,
            rope=0.5,
        )
        total = posterior.p_regression + posterior.p_improvement + posterior.p_equivalent
        assert total == pytest.approx(1.0)

    @allure.story("Bayesian compare")
    @allure.title("a large downward shift with small noise yields high regression probability")
    def test_clear_regression(self):
        posterior = scenario_delta_posterior(
            Sample(mean=10.0, iterations=3),
            Sample(mean=6.0, iterations=3),
            noise_floor_stdev=0.5,
            rope=0.5,
        )
        assert posterior.p_regression > _NEAR_CERTAIN

    @allure.story("Bayesian compare")
    @allure.title("a zero noise floor produces a degenerate point-mass verdict")
    def test_zero_noise_floor_is_degenerate(self):
        posterior = scenario_delta_posterior(
            Sample(mean=10.0, iterations=3),
            Sample(mean=8.0, iterations=1),
            noise_floor_stdev=0,
            rope=0.5,
        )
        assert posterior.delta_stdev == 0
        assert posterior.p_regression == float(1)
        assert posterior.ci_low == posterior.ci_high == posterior.delta_mean

    @allure.story("Bayesian compare")
    @allure.title("equal means leave the posterior dominated by practical equivalence")
    def test_equivalent_when_no_shift(self):
        posterior = scenario_delta_posterior(
            Sample(mean=7.0, iterations=3),
            Sample(mean=7.0, iterations=3),
            noise_floor_stdev=0.4,
            rope=0.5,
        )
        assert posterior.p_equivalent > posterior.p_regression
        assert posterior.p_equivalent > posterior.p_improvement
        assert posterior.p_regression == pytest.approx(posterior.p_improvement, abs=1e-9)


class TestPoolDeltas:
    @allure.story("Bayesian compare")
    @allure.title("pooling sums delta means and adds variances")
    def test_sum_and_variance(self):
        one = scenario_delta_posterior(
            Sample(mean=10.0, iterations=3),
            Sample(mean=9.5, iterations=3),
            noise_floor_stdev=1.0,
            rope=float(0),
        )
        pooled = pool_deltas([one, one], rope=float(0))
        assert pooled.delta_mean == pytest.approx(2 * one.delta_mean)
        assert pooled.delta_stdev == pytest.approx(one.delta_stdev * 2**0.5)

    @allure.story("Bayesian compare")
    @allure.title("pooling many small consistent dips detects a systematic bias each scenario hides")
    def test_portfolio_detects_systematic_drift(self):
        # Each scenario alone is ambiguous: a -0.6 dip against a 1.0 noise floor.
        dips = [
            scenario_delta_posterior(
                Sample(mean=10.0, iterations=3),
                Sample(mean=9.4, iterations=1),
                noise_floor_stdev=1.0,
                rope=float(0),
            )
            for _ in range(10)
        ]
        assert all(dip.p_regression < _AMBIGUOUS for dip in dips)

        pooled = pool_deltas(dips, rope=float(0))

        # Pooling concentrates the evidence: ~0.95 confident where each was ~0.70.
        assert pooled.p_regression > _CONFIDENT
        assert pooled.p_regression > max(dip.p_regression for dip in dips)


class TestProbBelow:
    @allure.story("Bayesian compare")
    @allure.title("identical Beta posteriors give a coin-flip inferiority probability")
    def test_identical(self):
        prob = prob_below(BetaParams(3, 3), BetaParams(3, 3))
        assert prob == pytest.approx(0.5, abs=2e-3)

    @allure.story("Bayesian compare")
    @allure.title("prob_below matches the analytic E[Y] for current uniform vs baseline Beta(2,1)")
    def test_analytic_uniform_vs_beta(self):
        # current ~ U(0,1), baseline ~ Beta(2,1): P(X<Y) = E[Y] = 2/3.
        prob = prob_below(BetaParams(2, 1), BetaParams(1, 1))
        assert prob == pytest.approx(2 / 3, abs=2e-3)

    @allure.story("Bayesian compare")
    @allure.title("prob_below matches the analytic E[X**2] for current Beta(2,1) vs baseline uniform")
    def test_analytic_beta_vs_uniform(self):
        # current ~ Beta(2,1), baseline ~ U(0,1): P(Y<X) = E[X**2] = 1/3.
        prob = prob_below(BetaParams(1, 1), BetaParams(2, 1))
        assert prob == pytest.approx(1 / 3, abs=2e-3)

    @allure.story("Bayesian compare")
    @allure.title("a current posterior shifted low scores high inferiority probability")
    def test_current_below(self):
        assert prob_below(BetaParams(7, 1), BetaParams(1, 7)) > _NEAR_CERTAIN

    @allure.story("Bayesian compare")
    @allure.title("a current posterior shifted high scores low inferiority probability")
    def test_current_above(self):
        assert prob_below(BetaParams(1, 7), BetaParams(7, 1)) < _NEGLIGIBLE


class TestElementInferiority:
    @allure.story("Bayesian compare")
    @allure.title("judge votes are preferred over iteration pass-counts when present")
    def test_prefers_judge_votes(self):
        verdict = element_inferiority(
            "e1",
            "e1",
            VoteCounts(yes=16, votes=18, passes=3, iterations=3),
            VoteCounts(yes=2, votes=6, passes=1, iterations=1),
        )
        assert verdict.resolution == "judges"
        assert verdict.p_regression > _HIGH
        assert verdict.p_improvement == pytest.approx(1 - verdict.p_regression)

    @allure.story("Bayesian compare")
    @allure.title("falls back to iteration pass-counts when no judge votes are retained")
    def test_iteration_fallback(self):
        verdict = element_inferiority(
            "e1",
            "e1",
            VoteCounts(yes=0, votes=0, passes=3, iterations=3),
            VoteCounts(yes=0, votes=0, passes=0, iterations=1),
        )
        assert verdict.resolution == "iterations"
        assert verdict.p_regression > _HALF

    @allure.story("Bayesian compare")
    @allure.title("reports 'none' resolution and a coin-flip when no data exists either way")
    def test_no_data(self):
        verdict = element_inferiority(
            "e1",
            "e1",
            VoteCounts(yes=0, votes=0, passes=0, iterations=0),
            VoteCounts(yes=0, votes=0, passes=0, iterations=0),
        )
        assert verdict.resolution == "none"
        assert verdict.p_regression == pytest.approx(0.5, abs=2e-3)


class TestVerdictForScenario:
    @allure.story("Bayesian compare")
    @allure.title("scenario verdict matches elements by id and skips unmatched ones")
    def test_matches_elements_by_id(self):
        baseline = _aggregate(
            scenario_id="s1",
            mean=10.0,
            iterations=3,
            rates=[_rate("kept", passes=3, iterations=3), _rate("dropped", passes=3, iterations=3)],
        )
        current = _aggregate(
            scenario_id="s1",
            mean=8.0,
            iterations=1,
            rates=[_rate("kept", passes=0, iterations=1), _rate("added", passes=1, iterations=1)],
        )

        verdict = verdict_for_scenario(baseline, current, noise_floor_stdev=1.0)

        assert verdict.scenario_id == "s1"
        assert [element.element_id for element in verdict.elements] == ["kept"]
        assert verdict.total.delta_mean == pytest.approx(-2.0)

    @allure.story("Bayesian compare")
    @allure.title("portfolio verdict pools scenario totals and counts them")
    def test_portfolio_pools(self):
        baseline = _aggregate(scenario_id="s", mean=10.0, iterations=3)
        verdicts = [
            verdict_for_scenario(
                baseline,
                _aggregate(scenario_id="s{0}".format(idx), mean=9.4, iterations=1),
                noise_floor_stdev=1.0,
                rope=float(0),
            )
            for idx in range(10)
        ]

        portfolio = portfolio_verdict(verdicts, rope=float(0))

        assert portfolio.scenario_count == 10
        assert portfolio.total.p_regression > _CONFIDENT


def _write_aggregate(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


class TestBayesFormat:
    @allure.story("Bayesian compare")
    @allure.title("scenario line carries the delta, credible interval, and three probabilities")
    def test_scenario_line(self):

        baseline = _aggregate_dict(scenario_id="s1", mean=10.0, iterations=3, total=10, rates=[])
        current = _aggregate_dict(scenario_id="s1", mean=6.0, iterations=3, total=10, rates=[])
        verdict = verdict_for_scenario(baseline, current, noise_floor_stdev=0.5)

        line = _bayes_report.format_scenario_line(verdict)

        assert line.startswith("[bayes] s1:")
        assert "Δ=-4.00" in line
        assert "P(reg)=" in line and "P(eq)=" in line and "P(imp)=" in line

    @allure.story("Bayesian compare")
    @allure.title("scenario block appends notable per-element rows above the confidence threshold")
    def test_scenario_block_surfaces_notable_elements(self):

        rates_base = [_rate("strong", passes=3, iterations=3), _rate("quiet", passes=2, iterations=3)]
        rates_cur = [_rate("strong", passes=0, iterations=1), _rate("quiet", passes=1, iterations=1)]
        baseline = _aggregate_dict(scenario_id="s1", mean=10.0, iterations=3, total=10, rates=rates_base)
        current = _aggregate_dict(scenario_id="s1", mean=6.0, iterations=1, total=10, rates=rates_cur)
        verdict = verdict_for_scenario(baseline, current, noise_floor_stdev=0.5)

        block = _bayes_report.format_scenario_block(verdict)

        assert block[0].startswith("[bayes] s1:")
        assert any("strong" in row for row in block[1:])


class TestBayesReportCommand:
    @allure.story("Bayesian compare")
    @allure.title("bayes-report prints a graded verdict per scenario plus a pooled portfolio line")
    def test_reports_scenarios_and_portfolio(self, tmp_path, monkeypatch, capsys):
        baselines_path = tmp_path / "baselines"
        baselines_path.mkdir()
        monkeypatch.setattr(baselines, "baselines_dir", lambda: baselines_path)
        results = tmp_path / "results"
        results.mkdir()
        for idx in range(3):
            scenario = "s{0}".format(idx)
            _pin_baseline(scenario, mean=10.0, noise=1.0, rates=[])
            _write_aggregate(
                results / "{0}_aggregate.json".format(scenario),
                _aggregate_dict(scenario_id=scenario, mean=9.0, iterations=1, total=10, rates=[]),
            )

        exit_code = _bayes_report.bayes_report_command(argparse.Namespace(results=str(results), rope=None))

        out = capsys.readouterr().out
        assert exit_code == 0
        assert out.count("[bayes] s") == 3
        assert "PORTFOLIO (3 scenarios)" in out
        assert "P(suite worse)=" in out

    @allure.story("Bayesian compare")
    @allure.title("bayes-report counts each scenario once when the archive holds duplicate aggregates")
    def test_deduplicates_archive_history(self, tmp_path, monkeypatch, capsys):
        baselines_path = tmp_path / "baselines"
        baselines_path.mkdir()
        monkeypatch.setattr(baselines, "baselines_dir", lambda: baselines_path)
        results = tmp_path / "results"
        results.mkdir()
        _pin_baseline("s0", mean=10.0, noise=1.0, rates=[])
        # Two historical aggregate files for the SAME scenario — must not double-count.
        _write_aggregate(
            results / "2026-01-01T00-00-00_aaa_s0_aggregate.json",
            _aggregate_dict(scenario_id="s0", mean=9.0, iterations=1, total=10, rates=[]),
        )
        _write_aggregate(
            results / "2026-02-02T00-00-00_bbb_s0_aggregate.json",
            _aggregate_dict(scenario_id="s0", mean=8.0, iterations=1, total=10, rates=[]),
        )

        exit_code = _bayes_report.bayes_report_command(argparse.Namespace(results=str(results), rope=None))

        out = capsys.readouterr().out
        assert exit_code == 0
        assert out.count("[bayes] s0:") == 1
        assert "PORTFOLIO (1 scenarios)" in out

    @allure.story("Bayesian compare")
    @allure.title("bayes-report skips scenarios with no pinned baseline")
    def test_skips_unpinned(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(baselines, "baselines_dir", lambda: tmp_path / "baselines")
        results = tmp_path / "results"
        results.mkdir()
        _write_aggregate(
            results / "orphan_aggregate.json",
            _aggregate_dict(scenario_id="orphan", mean=9.0, iterations=1, total=10, rates=[]),
        )

        exit_code = _bayes_report.bayes_report_command(argparse.Namespace(results=str(results), rope=None))

        out = capsys.readouterr().out
        assert exit_code == 0
        assert "no pinned baseline — skipped" in out
        assert "PORTFOLIO" not in out

    @allure.story("Bayesian compare")
    @allure.title("bayes-report returns 1 when the results directory is missing")
    def test_missing_results_dir(self, tmp_path, capsys):
        exit_code = _bayes_report.bayes_report_command(
            argparse.Namespace(results=str(tmp_path / "nope"), rope=None),
        )

        assert exit_code == 1
        assert "Results directory not found" in capsys.readouterr().err


class TestCompareAugmentation:
    @allure.story("Bayesian compare")
    @allure.title("compare prints a graded Bayesian line beneath the frequentist banner")
    def test_compare_emits_bayes_line(self, tmp_path, capsys):
        baseline_path = tmp_path / "base_aggregate.json"
        current_path = tmp_path / "cur_aggregate.json"
        _write_aggregate(
            baseline_path,
            _aggregate_dict(scenario_id="s1", mean=10.0, iterations=3, total=10, rates=[]),
        )
        _write_aggregate(
            current_path,
            _aggregate_dict(scenario_id="s1", mean=6.0, iterations=1, total=10, rates=[]),
        )

        exit_code = _compare.compare_command(
            argparse.Namespace(baseline=str(baseline_path), current=str(current_path)),
        )

        out = capsys.readouterr().out
        assert exit_code == 0
        assert "[bayes] s1:" in out
        assert "Scenario verdict:" in out  # frequentist banner still present
