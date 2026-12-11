"""Implementation of the ``benchmarks pr-comment`` subcommand.

Renders the advisory PR comment posted by the benchmark CI gate as a single markdown document on stdout:
a one-line headline badge, the pooled portfolio line, the per-scenario summary table, collapsible per-element /
glossary sections, and the narration diff. Scoring (frequentist auto-compare plus the graded Bayesian verdict) is
pure file IO — no engine run, no LLM calls.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from benchmarks.cli._auto_compare import Verdict, evaluate
from benchmarks.cli._bayes_report import bayes_verdict_for
from benchmarks.cli._narration_diff import build_turn_index, format_report
from benchmarks.cli._pr_comment_tables import (
    ScenarioSummary,
    format_elements_section,
    format_glossary,
    format_summary_table,
)
from benchmarks.cli._result_files import latest_aggregates
from benchmarks.harness.baselines import aggregate_from_dict
from benchmarks.harness.bayes._posterior import PortfolioVerdict
from benchmarks.harness.bayes._report import DEFAULT_ROPE, portfolio_verdict


def gather_summaries(results_dir: Path, rope: float) -> list[ScenarioSummary]:
    """Pair each scenario's frequentist verdict with its Bayesian drill-down."""
    aggregates = latest_aggregates(results_dir)
    verdicts = evaluate([aggregate_from_dict(payload) for payload in aggregates])
    return [
        ScenarioSummary(verdict=verdict, bayes=bayes_verdict_for(current, rope))
        for verdict, current in zip(verdicts, aggregates)
    ]


def pool_portfolio(summaries: list[ScenarioSummary], rope: float) -> PortfolioVerdict | None:
    """Pool the Bayesian scenario verdicts, or None when nothing is pinned."""
    scenarios = [summary.bayes for summary in summaries if summary.bayes is not None]
    if not scenarios:
        return None
    return portfolio_verdict(scenarios, rope=rope)


def narration_markdown(previous: str, current_dir: Path) -> str:
    """Render the narration diff, degrading gracefully when previous is absent."""
    previous_root = Path(previous)
    previous_index = build_turn_index(previous_root) if previous and previous_root.exists() else {}
    return format_report(previous_index, build_turn_index(current_dir))


_HEADING = "## 🎭 Benchmark comparison (previous main → this PR)"

_BADGE_REGRESSION = "🔴 Regression detected"
_BADGE_IMPROVEMENT = "🟢 Improvement"
_BADGE_CLEAN = "✅ No regression"
_BADGE_NO_BASELINE = "⚪ No pinned baselines yet"
_BADGE_NO_RESULTS = "⚪ No results produced"
_NO_BASELINE = "no_baseline"

_PORTFOLIO_LINE = (
    "**Portfolio ({count} scenarios):** ΣΔ {mean:+.2f} (95% CI {lo:+.2f} … {hi:+.2f}) · "
    "P(suite worse) {reg:.0%} · P(suite better) {imp:.0%}"
)
_NO_PORTFOLIO = "_No pinned baselines to pool — portfolio verdict unavailable._"

_FOOTER = (
    "_Advisory only — this check never blocks the merge (ADR-0002 / ADR-0009). "
    "Full results for both versions are attached as workflow artifacts._"
)


def _badge(verdicts: list[Verdict]) -> str:
    """Pick the headline badge from the worst-case classification across scenarios."""
    if not verdicts:
        return _BADGE_NO_RESULTS
    classes = {verdict.classification for verdict in verdicts}
    if "regression" in classes:
        return _BADGE_REGRESSION
    if classes == {_NO_BASELINE}:
        return _BADGE_NO_BASELINE
    if "improvement" in classes:
        return _BADGE_IMPROVEMENT
    return _BADGE_CLEAN


def format_headline(verdicts: list[Verdict]) -> str:
    """Render the heading line with its verdict badge."""
    return "{0} — {1}".format(_HEADING, _badge(verdicts))


def format_portfolio(portfolio: PortfolioVerdict | None) -> str:
    """Render the pooled portfolio-bias line."""
    if portfolio is None:
        return _NO_PORTFOLIO
    total = portfolio.total
    return _PORTFOLIO_LINE.format(
        count=portfolio.scenario_count,
        mean=total.delta_mean,
        lo=total.ci_low,
        hi=total.ci_high,
        reg=total.p_regression,
        imp=total.p_improvement,
    )


def format_comment(
    summaries: list[ScenarioSummary],
    portfolio: PortfolioVerdict | None,
    narration_markdown: str,
) -> str:
    """Assemble the full advisory PR comment as a single markdown document."""
    verdicts = [summary.verdict for summary in summaries]
    blocks = [
        format_headline(verdicts),
        "",
        format_portfolio(portfolio),
        "",
        format_summary_table(summaries),
        "",
        format_elements_section(summaries),
        "",
        format_glossary(),
        "",
        narration_markdown,
        "",
        _FOOTER,
    ]
    return "\n".join(blocks)


def pr_comment_command(args: argparse.Namespace) -> int:
    """Execute the ``pr-comment`` subcommand."""
    results_dir = Path(args.results)
    if not results_dir.is_dir():
        sys.stderr.write("Results directory not found: {0}\n".format(args.results))
        return 1
    rope = DEFAULT_ROPE if args.rope is None else args.rope
    summaries = gather_summaries(results_dir, rope)
    comment = format_comment(
        summaries,
        pool_portfolio(summaries, rope),
        narration_markdown(args.previous, results_dir),
    )
    sys.stdout.write("{0}\n".format(comment))
    return 0
