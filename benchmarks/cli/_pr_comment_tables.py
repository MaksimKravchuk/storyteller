"""Per-scenario summary table, collapsible per-element deltas and glossary for the ``pr-comment`` comment."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from benchmarks.cli._auto_compare import Verdict
from benchmarks.cli._bayes_report import notable_elements
from benchmarks.harness.bayes._posterior import ElementInferiority, ScenarioVerdict


_NO_BASELINE = "no_baseline"
_BLANK = "—"

_ROW_MARKER: Mapping[str, str] = MappingProxyType(
    {
        "regression": "🔴 regression",
        "improvement": "🟢 improvement",
        "noise": "✅ noise",
        "no_baseline": "⚪ no baseline",
    },
)

_TABLE_HEADER = "| Scenario | Mean (base → cur) | Δ/floor | P(reg) | Verdict |\n|---|---|---|---|---|"
_NO_ROWS = "_No scenarios scored — see job log._"


@dataclass(frozen=True)
class ScenarioSummary:
    """One scenario's frequentist verdict paired with its Bayesian drill-down."""

    verdict: Verdict
    bayes: ScenarioVerdict | None


def _mean_cell(verdict: Verdict) -> str:
    """Baseline→current mean cell (blank baseline when no pinned baseline)."""
    if verdict.classification == _NO_BASELINE:
        return "{0} → {1:.2f}".format(_BLANK, verdict.current_mean)
    return "{0:.2f} → {1:.2f}".format(verdict.baseline_mean, verdict.current_mean)


def _floor_cell(verdict: Verdict) -> str:
    """Delta-vs-noise-floor cell (blank when no pinned baseline)."""
    if verdict.classification == _NO_BASELINE:
        return _BLANK
    return "{0:+.2f}σ".format(verdict.delta_vs_noise_floor)


def _preg_cell(bayes: ScenarioVerdict | None) -> str:
    """Posterior P(regression) cell (blank when no Bayesian verdict)."""
    if bayes is None:
        return _BLANK
    return "{0:.0%}".format(bayes.total.p_regression)


def _summary_row(summary: ScenarioSummary) -> str:
    """Render one scenario's summary-table row."""
    verdict = summary.verdict
    return "| {0} | {1} | {2} | {3} | {4} |".format(
        verdict.scenario_id,
        _mean_cell(verdict),
        _floor_cell(verdict),
        _preg_cell(summary.bayes),
        _ROW_MARKER[verdict.classification],
    )


def format_summary_table(summaries: list[ScenarioSummary]) -> str:
    """Render the per-scenario verdict table."""
    if not summaries:
        return _NO_ROWS
    rows = [_TABLE_HEADER]
    rows.extend(_summary_row(summary) for summary in summaries)
    return "\n".join(rows)


_ELEMENT_HEADER = "| Element | Pass-rate (base → cur) | P(reg) |\n|---|---|---|"
_ELEMENTS_SUMMARY = "📊 Per-element deltas"
_NO_NOTABLE = "_No notable per-element movements above the confidence threshold._"

_GLOSSARY_SUMMARY = "❓ How to read this"
_GLOSSARY_BODY = "\n".join(
    [
        "- **Δ/floor** — mean-score change in units of the calibrated run-to-run noise floor (σ); within ±1σ is noise.",
        "- **P(reg)** — posterior probability the scenario regressed, graded over the region of practical "
        "equivalence. See ADR-0013.",
        "- **Portfolio** — pooled delta across every scenario; surfaces a systematic shift no single noisy "
        "scenario can.",
        "- Verdicts: ✅ noise · 🟢 improvement · 🔴 regression · ⚪ no pinned baseline.",
    ],
)


def details(summary_label: str, body: str) -> str:
    """Wrap a body in a collapsible markdown ``<details>`` block."""
    return "<details><summary>{0}</summary>\n\n{1}\n\n</details>".format(summary_label, body)


def _element_row(element: ElementInferiority) -> str:
    """Render one per-element pass-rate delta row."""
    return "| {0} | {1:.2f} → {2:.2f} | {3:.0%} |".format(
        element.label,
        element.baseline_rate,
        element.current_rate,
        element.p_regression,
    )


def _scenario_elements(summary: ScenarioSummary) -> list[str]:
    """Per-scenario element table, or empty when nothing notable moved."""
    if summary.bayes is None:
        return []
    notable = notable_elements(summary.bayes)
    if not notable:
        return []
    lines = ["", "#### {0}".format(summary.verdict.scenario_id), _ELEMENT_HEADER]
    lines.extend(_element_row(element) for element in notable)
    return lines


def format_elements_section(summaries: list[ScenarioSummary]) -> str:
    """Render the collapsible per-element deltas section."""
    lines: list[str] = []
    for summary in summaries:
        lines.extend(_scenario_elements(summary))
    body = "\n".join(lines).strip() or _NO_NOTABLE
    return details(_ELEMENTS_SUMMARY, body)


def format_glossary() -> str:
    """Render the collapsible 'how to read this' glossary."""
    return details(_GLOSSARY_SUMMARY, _GLOSSARY_BODY)
