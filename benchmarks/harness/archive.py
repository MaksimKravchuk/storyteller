"""Write scenario reports to ``benchmarks/results/`` with reproducibility meta.

Also owns the archive filename scheme (timestamp + sha + scenario stem), the JSON-safe serialisation of
:class:`ScenarioReport`, and persistence of :class:`ScenarioAggregate` artefacts.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from benchmarks.harness.report import render_markdown
from config import Config
from benchmarks.harness.types import CapturedTurn, ScenarioAggregate, ScenarioReport

_TIMESTAMP_FORMAT = "%Y-%m-%dT%H-%M-%S"
_SAFE_FILENAME_CHARS = frozenset("-.")


def _safe_char(char: str) -> str:
    """Return ``char`` unchanged when filesystem-safe; otherwise ``_``."""
    if char.isalnum() or char in _SAFE_FILENAME_CHARS:
        return char
    return "_"


def sanitise_filename(component: str) -> str:
    """Scrub filesystem-hostile characters from a filename component."""
    return "".join(_safe_char(char) for char in component)


def current_timestamp() -> str:
    """Return ``now`` formatted to match the archive filename timestamp style."""
    return datetime.now(timezone.utc).strftime(_TIMESTAMP_FORMAT)


def sha_fragment(sha: str) -> str:
    """Return a filesystem-safe 7-char SHA prefix (or ``nosha`` when empty)."""
    return sanitise_filename(sha[:7]) or "nosha"


def file_stem(report: ScenarioReport) -> str:
    """Build the ``<timestamp>_<sha>_<scenario>_iterN`` stem."""
    return "{0}_{1}_{2}_iter{3}".format(
        datetime.fromisoformat(report.started_at).strftime(_TIMESTAMP_FORMAT),
        sha_fragment(report.engine_git_sha),
        sanitise_filename(report.scenario_id),
        report.iteration,
    )


def _serialise_captured_turn(turn: CapturedTurn) -> dict:
    """Flatten a captured turn — ``TurnOutputs`` needs ``model_dump`` by hand."""
    return {
        "index": turn.index,
        "player_action": turn.player_action,
        "narration": turn.narration,
        "turn_outputs": turn.turn_outputs.model_dump(mode="json"),
        "duration_ms": turn.duration_ms,
    }


def report_to_serialisable(report: ScenarioReport) -> dict:
    """Convert a :class:`ScenarioReport` to a JSON-safe dict."""
    payload = asdict(report)
    payload["captured_turns"] = [_serialise_captured_turn(turn) for turn in report.captured_turns]
    return payload


_RESULTS_DIR_NAME = "results"
_ENCODING = "utf-8"


def package_dir(name: str) -> Path:
    """Return ``benchmarks/<name>``, creating it on first access."""
    path = Path(__file__).resolve().parent.parent / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def results_dir() -> Path:
    """Return the archive directory, creating it on first access."""
    return package_dir(_RESULTS_DIR_NAME)


def engine_model_summary(cfg: Config) -> dict[str, str]:
    """Capture the engine's per-role model ids for the reproducibility header."""
    return {
        "director_model": cfg.director_model,
        "agent_model": cfg.agent_model,
        "narrator_model": cfg.narrator_model,
        "dramaturge_model": cfg.dramaturge_model,
        "dramaturge_enabled": str(cfg.dramaturge_enabled).lower(),
    }


def write_pair(stem: str, payload: Any, markdown: str) -> tuple[Path, Path]:
    """Persist a sibling ``<stem>.json`` + ``<stem>.md`` pair under ``results_dir``."""
    base = results_dir() / stem
    json_path = base.with_suffix(".json")
    md_path = base.with_suffix(".md")
    json_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False),
        encoding=_ENCODING,
    )
    md_path.write_text(markdown, encoding=_ENCODING)
    return json_path, md_path


def write_report(report: ScenarioReport) -> tuple[Path, Path]:
    """Persist both JSON + markdown artefacts. Returns their paths."""
    return write_pair(file_stem(report), report_to_serialisable(report), render_markdown(report))


def current_git_sha() -> str:
    """Return ``git rev-parse HEAD`` for the checkout; empty string when git or the repo is unavailable."""
    try:
        done = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return ""
    return done.stdout.strip()


def _render_markdown(aggregate: ScenarioAggregate, sha: str) -> str:
    """Render a compact aggregate report as markdown."""
    lines = [
        "# {0} — aggregate".format(aggregate.scenario_label),
        "",
        "- Scenario: `{0}`".format(aggregate.scenario_id),
        "- Iterations: {0}".format(aggregate.iterations),
        "- Engine SHA: `{0}`".format(sha or "nosha"),
        "- Total base: {0}".format(aggregate.total_base),
        "- Mean awarded: {0:.2f}".format(aggregate.mean_awarded),
        "- Stdev: {0:.2f}".format(aggregate.stdev_awarded),
        "- Range: [{0}, {1}]".format(aggregate.min_awarded, aggregate.max_awarded),
        "- Per-iteration totals: {0}".format(aggregate.iteration_totals),
        "",
        "## Element pass rates",
        "",
        "| element | base | passes |",
        "| --- | --- | --- |",
    ]
    for pass_rate in aggregate.element_pass_rates:
        lines.append(
            "| {0} | {1} | {2}/{3} |".format(
                pass_rate.label,
                pass_rate.base_value,
                pass_rate.passes,
                pass_rate.iterations,
            ),
        )
    lines.append("")
    return "\n".join(lines)


def write_aggregate(
    aggregate: ScenarioAggregate,
    sha: str,
    engine_models: dict[str, str] | None = None,
) -> tuple[Path, Path]:
    """Persist a JSON + markdown aggregate next to the per-iteration files."""
    payload = asdict(aggregate)
    payload["engine_git_sha"] = sha
    payload["engine_models"] = dict(engine_models or {})
    stem = "{0}_{1}_{2}_aggregate".format(
        current_timestamp(), sha_fragment(sha), sanitise_filename(aggregate.scenario_id)
    )
    return write_pair(stem, payload, _render_markdown(aggregate, sha))
