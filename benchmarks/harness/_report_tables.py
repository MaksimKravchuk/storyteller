"""Element-table and witness-appendix rendering for the markdown report."""

from __future__ import annotations

from typing import TYPE_CHECKING

from benchmarks.harness.types import KIND_DETERMINISTIC, KIND_EVIDENCE_LLM

if TYPE_CHECKING:
    from benchmarks.harness.types import ElementScore, JudgeVote


_ELLIPSIS = "…"
_PIPE = "|"
_ESCAPED_PIPE = r"\|"


def truncate_quote(text: str, limit: int) -> str:
    """Truncate a quote so it fits on a single report line."""
    if len(text) <= limit:
        return text
    return "{0}{1}".format(text[: limit - 1], _ELLIPSIS)


def escape_pipes(text: str) -> str:
    """Escape ``|`` so it does not break GFM table cells."""
    return text.replace(_PIPE, _ESCAPED_PIPE)


_CHECK = "✓"
_CROSS = "✗"
_SPLIT_SYMBOL = "⚖"
_DETERMINISTIC_QUOTE_LIMIT = 80
_EVIDENCE_QUOTE_LIMIT = 120
_VERDICT_PANEL_COLLAPSED = "PANEL_COLLAPSED"


def _verdict_symbol(score: ElementScore) -> str:
    """Map an element score onto a display symbol."""
    if score.awarded == score.base_value:
        return _CHECK
    if score.awarded == 0:
        return _CROSS
    return _SPLIT_SYMBOL


def _agreement_cell(score: ElementScore) -> str:
    """Inline summary for the agreement column."""
    if score.kind == KIND_DETERMINISTIC:
        return "det."
    if score.majority_verdict == _VERDICT_PANEL_COLLAPSED:
        return "panel collapsed"
    return "{0}/{1} YES ({2})".format(score.k_yes, score.n_total, score.majority_verdict)


def _deterministic_evidence(score: ElementScore) -> str:
    """Render the evidence cell for a deterministic element."""
    reason = escape_pipes(score.reason or "")
    if score.evidence_quote:
        quote = escape_pipes(score.evidence_quote)
        return "{0} — `{1}`".format(reason, truncate_quote(quote, _DETERMINISTIC_QUOTE_LIMIT))
    return reason


def _evidence_llm_evidence(score: ElementScore) -> str:
    """Render the evidence cell for an evidence-LLM element."""
    valid_yes = [vote for vote in score.votes if vote.verdict == "YES" and vote.quote_verified]
    if valid_yes:
        quote = escape_pipes(valid_yes[0].quote)
        return "> {0}".format(truncate_quote(quote, _EVIDENCE_QUOTE_LIMIT))
    if score.majority_verdict == _VERDICT_PANEL_COLLAPSED:
        return "panel collapsed — every judge errored"
    return "no quote cited by any witness"


def _evidence_cell(score: ElementScore) -> str:
    """Render the most informative cited quote or reason on one line."""
    if score.kind == KIND_DETERMINISTIC:
        return _deterministic_evidence(score)
    return _evidence_llm_evidence(score)


def _table_row(score: ElementScore) -> str:
    """Format one element score as a GFM table row."""
    return "| {label} | {verdict} | {awarded}/{base} | {agreement} | {evidence} |".format(
        label=escape_pipes(score.label),
        verdict=_verdict_symbol(score),
        awarded=score.awarded,
        base=score.base_value,
        agreement=_agreement_cell(score),
        evidence=_evidence_cell(score),
    )


def render_element_table(scores: list[ElementScore]) -> list[str]:
    """Render the one-row-per-element score table."""
    lines = [
        "## Elements",
        "",
        "| Element | Verdict | Points | Agreement | Evidence |",
        "| --- | --- | --- | --- | --- |",
    ]
    lines.extend(_table_row(score) for score in scores)
    return lines


_APPENDIX_QUOTE_LIMIT = 240
_NO_REASONING_PLACEHOLDER = "(no reasoning)"


def _vote_status_tag(vote: JudgeVote) -> str:
    """Short ``YES/NO/ERROR`` tag for appendix rows, including quote state."""
    if vote.verdict == "ERROR":
        return "ERROR ({0})".format(vote.error or "unknown")
    suffix = "" if vote.quote_verified else " (no valid quote)"
    return "{0}{1}".format(vote.verdict, suffix)


def _vote_line(vote: JudgeVote) -> str:
    """Format one judge's vote as an appendix bullet."""
    return "- **{model}** ({provider}) — {status} — {reasoning}".format(
        model=vote.model_id,
        provider=vote.provider,
        status=_vote_status_tag(vote),
        reasoning=vote.reasoning or _NO_REASONING_PLACEHOLDER,
    )


def _vote_entries(votes: list[JudgeVote]) -> list[str]:
    """Render every vote for one element (bullet + optional quote)."""
    lines: list[str] = []
    for vote in votes:
        lines.append(_vote_line(vote))
        if vote.quote:
            lines.append("    > {0}".format(truncate_quote(vote.quote, _APPENDIX_QUOTE_LIMIT)))
    return lines


def _element_section(score: ElementScore) -> list[str]:
    """Render the appendix block for one evidence-LLM element."""
    header = "### {0} (awarded {1}/{2})".format(score.label, score.awarded, score.base_value)
    if not score.votes:
        return ["", header, "_No votes recorded._"]
    return ["", header, *_vote_entries(score.votes)]


def render_appendix(scores: list[ElementScore]) -> list[str]:
    """Render a per-element judge vote appendix when any panel data exists."""
    evidence_scores = [score for score in scores if score.kind == KIND_EVIDENCE_LLM]
    if not evidence_scores:
        return []
    lines = ["## Witness appendix"]
    for score in evidence_scores:
        lines.extend(_element_section(score))
    return lines
