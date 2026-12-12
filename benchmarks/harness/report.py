"""Render a :class:`ScenarioReport` as markdown for humans: header, element table, appendix, turn log."""

from __future__ import annotations

from typing import TYPE_CHECKING

from benchmarks.harness._report_tables import render_appendix, render_element_table

if TYPE_CHECKING:
    from benchmarks.harness.types import CapturedTurn, ScenarioReport, SkippedCandidate


_SMALL_PANEL_WARNING_THRESHOLD = 3
_EMPTY_PANEL_LABEL = "(empty panel)"


def _percent(awarded: int, base: int) -> int:
    """Round the ``awarded / base`` ratio to a whole percent."""
    if base == 0:
        return 0
    return round(100 * awarded / base)


def _warning_suffix(panel_size: int) -> str:
    """Return the small-panel warning badge when the panel is undersized."""
    if panel_size < _SMALL_PANEL_WARNING_THRESHOLD:
        return " ⚠ small-panel run"
    return ""


def _skip_line(skip: SkippedCandidate) -> str:
    """Format one skipped roster entry as a bullet."""
    return "- `{0}` ({1}): {2}".format(skip.model_id, skip.provider, skip.reason)


def _base_header(report: ScenarioReport) -> list[str]:
    """Render the scenario identity + reproducibility lines."""
    panel_labels = ", ".join(member.model_id for member in report.panel) or _EMPTY_PANEL_LABEL
    models = report.engine_models
    return [
        "# Scenario: {0}".format(report.scenario_label),
        "",
        "- Scenario id: `{0}`".format(report.scenario_id),
        "- Iteration: {0}".format(report.iteration),
        "- Started at: {0}".format(report.started_at),
        "- Engine SHA: `{0}`".format(report.engine_git_sha or "(unset)"),
        "- Engine models: director=`{0}` agent=`{1}` narrator=`{2}` dramaturge=`{3}` (enabled={4})".format(
            models.get("director_model", ""),
            models.get("agent_model", ""),
            models.get("narrator_model", ""),
            models.get("dramaturge_model", ""),
            models.get("dramaturge_enabled", ""),
        ),
        "- Judge panel ({0}): {1}{2}".format(
            len(report.panel),
            panel_labels,
            _warning_suffix(len(report.panel)),
        ),
        "- Duration: {0:.1f}s".format(report.duration_seconds),
        "",
    ]


def render_header(report: ScenarioReport) -> list[str]:
    """Build the report preamble — title, metadata, score banner."""
    lines = _base_header(report)
    lines.append(
        "## Score: **{0} / {1}** ({2}%)".format(
            report.total_awarded,
            report.total_base,
            _percent(report.total_awarded, report.total_base),
        ),
    )
    lines.append("")
    if report.skipped_panel_candidates:
        lines.append("### Skipped panel candidates")
        lines.extend(_skip_line(skip) for skip in report.skipped_panel_candidates)
        lines.append("")
    return lines


def _dialogue_lines(turn: CapturedTurn) -> list[str]:
    """Render one turn's dialogue block — empty list when silent."""
    if not turn.turn_outputs.dialogue:
        return []
    lines = ["", "_Dialogue:_"]
    for entry in turn.turn_outputs.dialogue:
        contest = " [{0}]".format(entry.contest_roll) if entry.contest_roll else ""
        lines.append("- **{0}**{1}: {2}".format(entry.npc_name, contest, entry.response))
    return lines


def _npc_turn_lines(turn: CapturedTurn) -> list[str]:
    """Render one turn's NPC-turns block — empty list when none ran."""
    if not turn.turn_outputs.npc_turns:
        return []
    lines = ["", "_NPC turns:_"]
    for npc_turn in turn.turn_outputs.npc_turns:
        lines.append(
            "- {0} [{1}]: {2}".format(npc_turn.npc_name, npc_turn.action_type, npc_turn.action),
        )
    return lines


def _turn_block(turn: CapturedTurn) -> list[str]:
    """Render the full block for one captured turn."""
    header = [
        "",
        "### Turn {0} — {1}ms".format(turn.index, turn.duration_ms),
        "**Player**: {0}".format(turn.player_action),
    ]
    footer = ["", "**Narration**: {0}".format(turn.narration)]
    return [*header, *_dialogue_lines(turn), *_npc_turn_lines(turn), *footer]


def render_turn_log(report: ScenarioReport) -> list[str]:
    """Render the player-visible transcript turn by turn."""
    lines = ["## Captured turns"]
    for turn in report.captured_turns:
        lines.extend(_turn_block(turn))
    return lines


def render_markdown(report: ScenarioReport) -> str:
    """Return the full markdown report for a single scenario iteration."""
    lines = render_header(report)
    lines.extend(render_element_table(report.element_scores))
    lines.append("")
    lines.extend(render_appendix(report.element_scores))
    lines.append("")
    lines.extend(render_turn_log(report))
    return "\n".join(lines)
