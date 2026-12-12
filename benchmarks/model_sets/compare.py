"""Cross-set comparison report — entry point.

Walks ``benchmarks/results/`` and renders one markdown table per scenario
that puts baseline / max / optimal / economy side-by-side. Reads aggregate
JSON files where they exist and falls back to per-iteration JSONs (so
partial-success scenarios still appear, with the iteration count visible).
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from benchmarks.model_sets._gather import SetScore, gather


_MISSING = "—"
_UNKNOWN = "?"
_DRAMATURGE_KEY = "dramaturge_enabled"
_FULL_ITERATIONS = 3


def format_score(score: SetScore | None) -> str:
    """Render the ``mean / base (n=…)`` cell, badging undersized iterations."""
    if score is None:
        return _MISSING
    badge = "" if score.iterations >= _FULL_ITERATIONS else " ⚠"
    return "{0:.2f} / {1} (n={2}){3}".format(score.mean, score.total_base, score.iterations, badge)


def format_iterations(score: SetScore | None) -> str:
    """Render the per-iteration totals tuple, or ``—`` when missing."""
    if score is None:
        return _MISSING
    return str(score.iteration_totals)


def _models_parts(models: dict[str, str]) -> list[str]:
    parts = [
        "director=`{0}`".format(models.get("director_model", _UNKNOWN)),
        "agent=`{0}`".format(models.get("agent_model", _UNKNOWN)),
        "narrator=`{0}`".format(models.get("narrator_model", _UNKNOWN)),
    ]
    if _DRAMATURGE_KEY in models:
        parts.append(
            "dramaturge=`{0}` (enabled={1})".format(
                models.get("dramaturge_model", _UNKNOWN),
                models.get(_DRAMATURGE_KEY, _UNKNOWN),
            ),
        )
    return parts


def format_models(score: SetScore | None) -> str:
    """Render the engine-models cell from a score's ``engine_models`` dict."""
    if score is None or not score.engine_models:
        return _MISSING
    return " ".join(_models_parts(score.engine_models))


@dataclass(frozen=True)
class Comparison:
    """Inputs for the rendering functions."""

    sets: tuple[str, ...]
    scenarios: tuple[str, ...]
    results_dir: Path


def _summary_table(comparison: Comparison) -> list[str]:
    header = " | ".join(comparison.sets)
    sep = " | ".join("---" for _ in comparison.sets)
    lines = [
        "## Summary (mean awarded / total base)",
        "",
        "| scenario | {0} |".format(header),
        "| --- | {0} |".format(sep),
    ]
    for sid in comparison.scenarios:
        cells = [format_score(gather(comparison.results_dir, name, sid)) for name in comparison.sets]
        lines.append("| `{0}` | {1} |".format(sid, " | ".join(cells)))
    lines.append("")
    return lines


def _scenario_block(scenario_id: str, comparison: Comparison) -> list[str]:
    lines = [
        "## `{0}`".format(scenario_id),
        "",
        "| set | mean / base | iterations | engine |",
        "| --- | --- | --- | --- |",
    ]
    for set_name in comparison.sets:
        score = gather(comparison.results_dir, set_name, scenario_id)
        cells = [set_name, format_score(score), format_iterations(score), format_models(score)]
        lines.append("| **{0}** | {1} | {2} | {3} |".format(*cells))
    lines.append("")
    return lines


def render(comparison: Comparison) -> str:
    """Render the full cross-set comparison report as a markdown string."""
    lines = ["# Model-set comparison", ""]
    lines.extend(_summary_table(comparison))
    for sid in comparison.scenarios:
        lines.extend(_scenario_block(sid, comparison))
    return "\n".join(lines)


_RESULTS_DIR = Path(__file__).resolve().parent.parent / "results"
_REPORT_PATH = Path(__file__).resolve().parent / "comparison.md"

_COMPARISON = Comparison(
    sets=("baseline", "max", "optimal", "economy"),
    scenarios=(
        "memory_follow_up_marcus",
        "memory_follow_up_marcus_graph_only",
        "autonomy_three_guards_tavern",
        "escalation_guard_assault",
        "npc_autonomy_murder_plot",
    ),
    results_dir=_RESULTS_DIR,
)


def main() -> int:
    body = render(_COMPARISON)
    _REPORT_PATH.write_text(body, encoding="utf-8")
    sys.stdout.write(body)
    sys.stdout.write("\n\nReport written to: {0}\n".format(_REPORT_PATH))
    return 0


if __name__ == "__main__":
    sys.exit(main())
