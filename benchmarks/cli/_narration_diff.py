"""Implementation of the ``benchmarks narration-diff`` subcommand.

Pairs per-iteration result archives from a previous and a current run by
``scenario_id`` and turn ``index``, then renders a markdown narration diff.
Aggregate ``*_aggregate.json`` files are skipped — they carry no narration.
When the previous directory is absent (e.g. no baseline artifact downloaded
yet), the report degrades gracefully to a current-only listing. The renderer is deterministic and side-effect free;
for prose narration a labelled ``previous`` / ``current`` blockquote pair reads more clearly than a line-based
unified diff, so that is what it emits for changed turns.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchmarks.cli._result_files import iter_iteration_files, load_per_iteration_payload


@dataclass(frozen=True)
class TurnText:
    """One captured turn's player action + narration, for cross-version diffing."""

    index: int
    player_action: str
    narration: str


ScenarioIndex = dict[str, list[TurnText]]


_HEADING = "## 📖 Narration diff (previous → current)"
_NO_CURRENT = "_No current results found._"
_NO_BASELINE = "_No baseline content available — first run or no prior artifact._"
_NEW_SCENARIO = "_New scenario — no prior version to compare._"
_UNCHANGED = "_unchanged_"
_NO_PRIOR_TURN = "_no prior turn at this index_"
_REMOVED_TURN = "_turn {0} present in previous version only_"


def _blockquote(label: str, narration: str) -> list[str]:
    """Render a labelled markdown blockquote for one narration body.

    Emits a blank line before the label and between the label and the
    quote. Without the separators, GitHub-flavoured markdown folds the
    ``_current:_`` label and its quote into the *previous* blockquote as a
    lazy continuation, so the two narrations render merged into one quote.
    """
    narration_lines = narration.splitlines() or [""]
    quoted = "\n".join("> {0}".format(line) for line in narration_lines)
    return ["", "_{0}:_".format(label), "", quoted]


def _format_turn(previous: TurnText | None, current: TurnText) -> list[str]:
    """Render one current turn against its previous-version counterpart."""
    lines = ["", "**Turn {0}** — `{1}`".format(current.index, current.player_action)]
    if previous is None:
        lines.extend(["", _NO_PRIOR_TURN])
        lines.extend(_blockquote("current", current.narration))
    elif previous.narration == current.narration:
        lines.extend(["", _UNCHANGED])
    else:
        lines.extend(_blockquote("previous", previous.narration))
        lines.extend(_blockquote("current", current.narration))
    return lines


def _previous_by_index(previous_turns: list[TurnText] | None) -> dict[int, TurnText]:
    """Index previous-version turns by their turn index."""
    if previous_turns is None:
        return {}
    return {turn.index: turn for turn in previous_turns}


def _removed_turn_lines(previous_turns: list[TurnText] | None, current: list[TurnText]) -> list[str]:
    """Note turns present in the previous version but absent from the current one."""
    current_indices = {turn.index for turn in current}
    lines: list[str] = []
    for turn in previous_turns or []:
        if turn.index not in current_indices:
            lines.extend(["", _REMOVED_TURN.format(turn.index)])
    return lines


def _format_scenario(
    scenario_id: str,
    previous_turns: list[TurnText] | None,
    current: list[TurnText],
    has_baseline: bool,
) -> list[str]:
    """Render one scenario's per-turn narration diff."""
    lines = ["", "### {0}".format(scenario_id)]
    if has_baseline and previous_turns is None:
        lines.append(_NEW_SCENARIO)
    previous_index = _previous_by_index(previous_turns)
    for turn in current:
        lines.extend(_format_turn(previous_index.get(turn.index), turn))
    lines.extend(_removed_turn_lines(previous_turns, current))
    return lines


def format_report(previous: ScenarioIndex, current: ScenarioIndex) -> str:
    """Render the full markdown narration-diff report."""
    lines = [_HEADING]
    if not current:
        lines.append(_NO_CURRENT)
        return "\n".join(lines)
    has_baseline = bool(previous)
    if not has_baseline:
        lines.append(_NO_BASELINE)
    for scenario_id in sorted(current):
        previous_turns = previous.get(scenario_id)
        current_turns = current[scenario_id]
        lines.extend(_format_scenario(scenario_id, previous_turns, current_turns, has_baseline))
    return "\n".join(lines)


_PATH_NOT_FOUND_EXIT_CODE = 2


def _turns_from_payload(payload: dict[str, Any]) -> list[TurnText]:
    """Extract the ordered list of turns from one per-iteration payload."""
    return [
        TurnText(
            index=raw.get("index", 0),
            player_action=raw.get("player_action", ""),
            narration=raw.get("narration", ""),
        )
        for raw in payload.get("captured_turns", [])
    ]


def build_turn_index(root: Path) -> ScenarioIndex:
    """Map ``scenario_id -> turns`` using the first iteration seen per scenario."""
    index: ScenarioIndex = {}
    for candidate in iter_iteration_files(root):
        payload = load_per_iteration_payload(candidate)
        if payload is None:
            continue
        scenario_id = payload.get("scenario_id")
        if not scenario_id or scenario_id in index:
            continue
        index[scenario_id] = _turns_from_payload(payload)
    return index


def narration_diff_command(args: argparse.Namespace) -> int:
    """Execute the ``narration-diff`` subcommand."""
    current_root = Path(args.current)
    if not current_root.exists():
        sys.stderr.write("Current results path not found: {0}\n".format(current_root))
        return _PATH_NOT_FOUND_EXIT_CODE
    previous_root = Path(args.previous)
    previous_index = build_turn_index(previous_root) if previous_root.exists() else {}
    current_index = build_turn_index(current_root)
    sys.stdout.write("{0}\n".format(format_report(previous_index, current_index)))
    return 0
