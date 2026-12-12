"""Write scenario reports to ``benchmarks/results/`` with reproducibility meta.

Also owns the archive filename scheme (timestamp + sha + scenario stem) and the JSON-safe serialisation of
:class:`ScenarioReport`.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from benchmarks.harness.report import render_markdown
from benchmarks.harness.types import CapturedTurn, PanelMember, ScenarioReport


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


def _panel_member_to_dict(member: PanelMember) -> dict[str, str]:
    """Render a :class:`PanelMember` as a JSON-safe dict."""
    return {"provider": member.provider, "model_id": member.model_id}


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
    payload["panel"] = [_panel_member_to_dict(member) for member in report.panel]
    return payload


_RESULTS_DIR_NAME = "results"
_ENCODING = "utf-8"


def results_dir() -> Path:
    """Return the archive directory, creating it on first access."""
    package_root = Path(__file__).resolve().parent.parent
    archive_path = package_root / _RESULTS_DIR_NAME
    archive_path.mkdir(parents=True, exist_ok=True)
    return archive_path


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
