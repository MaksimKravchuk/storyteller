"""Bayesian benchmark-comparison verdicts: text formatting plus the offline ``benchmarks bayes-report`` subcommand.

Reads current ``*_aggregate.json`` files from a results directory, compares each
against its git-tracked pinned baseline, and prints graded Bayesian verdicts plus
a pooled portfolio-bias line. Pure file IO — no engine run, no LLM calls.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from benchmarks.cli._result_files import latest_aggregates
from benchmarks.harness import baselines
from benchmarks.harness.bayes._posterior import ElementInferiority, PortfolioVerdict, ScenarioVerdict
from benchmarks.harness.bayes._report import DEFAULT_ROPE, portfolio_verdict, verdict_for_scenario


_LABEL_COL_WIDTH = 44
_NOTABLE_THRESHOLD = 0.7  # surface elements whose move clears this confidence

_SCENARIO_LINE = (
    "[bayes] {sid}: Δ={mean:+.2f} [95% CI {lo:+.2f}, {hi:+.2f}]  P(reg)={reg:.2f} P(eq)={eq:.2f} P(imp)={imp:.2f}"
)
_PORTFOLIO_LINE = (
    "[bayes] PORTFOLIO ({count} scenarios): ΣΔ={mean:+.2f} [95% CI {lo:+.2f}, {hi:+.2f}]  "
    "P(suite worse)={reg:.2f} P(eq)={eq:.2f} P(suite better)={imp:.2f}"
)
_ELEMENT_LINE = "    {label:<44} {base:.2f}→{cur:.2f}  P(reg)={reg:.2f}  [{res}]"


def format_scenario_line(verdict: ScenarioVerdict) -> str:
    """Render the one-line per-scenario total-score verdict."""
    total = verdict.total
    return _SCENARIO_LINE.format(
        sid=verdict.scenario_id,
        mean=total.delta_mean,
        lo=total.ci_low,
        hi=total.ci_high,
        reg=total.p_regression,
        eq=total.p_equivalent,
        imp=total.p_improvement,
    )


def format_portfolio_line(portfolio: PortfolioVerdict) -> str:
    """Render the pooled portfolio-bias verdict line."""
    total = portfolio.total
    return _PORTFOLIO_LINE.format(
        count=portfolio.scenario_count,
        mean=total.delta_mean,
        lo=total.ci_low,
        hi=total.ci_high,
        reg=total.p_regression,
        eq=total.p_equivalent,
        imp=total.p_improvement,
    )


def _format_element_line(element: ElementInferiority) -> str:
    """Render one notable per-element Beta-Binomial row."""
    return _ELEMENT_LINE.format(
        label=element.label[:_LABEL_COL_WIDTH],
        base=element.baseline_rate,
        cur=element.current_rate,
        reg=element.p_regression,
        res=element.resolution,
    )


def notable_elements(verdict: ScenarioVerdict) -> list[ElementInferiority]:
    """Elements whose regression or improvement probability clears the threshold."""
    return [
        element
        for element in verdict.elements
        if max(element.p_regression, element.p_improvement) >= _NOTABLE_THRESHOLD
    ]


def format_scenario_block(verdict: ScenarioVerdict) -> list[str]:
    """Scenario verdict line followed by its notable per-element rows."""
    lines = [format_scenario_line(verdict)]
    lines.extend(_format_element_line(element) for element in notable_elements(verdict))
    return lines


def bayes_verdict_for(current: dict, rope: float) -> ScenarioVerdict | None:
    """Graded Bayesian verdict against the pinned baseline, or None when unpinned."""
    baseline = baselines.read_baseline(current["scenario_id"])
    if baseline is None:
        return None
    return verdict_for_scenario(
        baselines.aggregate_to_dict(baseline.aggregate),
        current,
        noise_floor_stdev=baseline.noise_floor_stdev,
        rope=rope,
    )


def _write(line: str) -> None:
    sys.stdout.write("{0}\n".format(line))


def _verdict_for(current: dict, rope: float) -> ScenarioVerdict | None:
    """Scenario verdict against the pinned baseline, printing a skip line when unpinned."""
    verdict = bayes_verdict_for(current, rope)
    if verdict is None:
        _write("[bayes] {0}: no pinned baseline — skipped".format(current["scenario_id"]))
    return verdict


def _collect_verdicts(results_dir: Path, rope: float) -> list[ScenarioVerdict]:
    """Compute one verdict per scenario, printing each block."""
    verdicts: list[ScenarioVerdict] = []
    for current in latest_aggregates(results_dir):
        verdict = _verdict_for(current, rope)
        if verdict is None:
            continue
        verdicts.append(verdict)
        for line in format_scenario_block(verdict):
            _write(line)
    return verdicts


def bayes_report_command(args: argparse.Namespace) -> int:
    """Execute the ``bayes-report`` subcommand."""
    rope = DEFAULT_ROPE if args.rope is None else args.rope
    results_dir = Path(args.results)
    if not results_dir.is_dir():
        sys.stderr.write("Results directory not found: {0}\n".format(args.results))
        return 1
    verdicts = _collect_verdicts(results_dir, rope)
    if verdicts:
        _write("")
        _write(format_portfolio_line(portfolio_verdict(verdicts, rope=rope)))
    return 0
