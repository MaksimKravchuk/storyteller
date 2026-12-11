"""Evidence-citing LLM judges for benchmark scoring.

Covers turn-text rendering + quote verification, parsing raw judge replies into :class:`JudgeVote` records, and
dispatching one judge x one element call (with a single JSON-reminder retry).
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass

from loguru import logger

from benchmarks.harness.types import CapturedTurn, EvidencePromptSpec, JudgeVerdict, JudgeVote, PanelMember
from cast._reliability_metrics import record_judge_error
from config import Config, get_api_key_for_provider
from defaults.models import ModelConfig
from llm.factory import create_llm_client
from llm.message import Message, OutputFormat, Role


QUOTE_MATCH_MIN_CHARS = 8
_TURN_EXCERPT_CHAR_BUDGET = 4000
_TRUNCATION_NOTE = "\n[...excerpt truncated...]"
_SMART_PUNCTUATION = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
    },
)


def _normalise(text: str) -> str:
    """Lowercase, fold smart punctuation, and collapse whitespace for forgiving matching."""
    folded = text.translate(_SMART_PUNCTUATION)
    return re.sub(r"\s+", " ", folded.strip().lower())


def quote_matches(quote: str, turn_text: str) -> bool:
    """Return True when ``quote`` is an exact (case-folded) substring of ``turn_text``."""
    if not quote or len(quote.strip()) < QUOTE_MATCH_MIN_CHARS:
        return False
    return _normalise(quote) in _normalise(turn_text)


def _render_turn(turn: CapturedTurn) -> list[str]:
    """Format one captured turn as a list of lines for judge consumption."""
    lines = [
        "--- TURN {0} ---".format(turn.index),
        "PLAYER: {0}".format(turn.player_action),
    ]
    for entry in turn.turn_outputs.dialogue:
        contest = " [{0}]".format(entry.contest_roll) if entry.contest_roll else ""
        lines.append("{0} says{1}: {2}".format(entry.npc_name, contest, entry.response))
    for npc_turn in turn.turn_outputs.npc_turns:
        lines.append(
            "{0} [{1}]: {2}".format(npc_turn.npc_name, npc_turn.action_type, npc_turn.action),
        )
    for interaction in turn.turn_outputs.object_interactions:
        lines.append("OBJECT: {0}".format(interaction))
    lines.append("NARRATION: {0}".format(turn.narration))
    return lines


def turn_text_for_spec(spec: EvidencePromptSpec, captured_turns: list[CapturedTurn]) -> str:
    """Return the captured text the spec pins to, concatenated when unpinned."""
    if spec.evidence_turn is None:
        turns: list[CapturedTurn] = list(captured_turns)
    else:
        turns = [captured_turns[spec.evidence_turn]]
    parts: list[str] = []
    for turn in turns:
        parts.extend(_render_turn(turn))
    joined = "\n".join(parts)
    if len(joined) > _TURN_EXCERPT_CHAR_BUDGET:
        return "{0}{1}".format(joined[:_TURN_EXCERPT_CHAR_BUDGET], _TRUNCATION_NOTE)
    return joined


_VERDICT_YES: JudgeVerdict = "YES"
_VERDICT_NO: JudgeVerdict = "NO"
_VERDICT_ERROR: JudgeVerdict = "ERROR"
_PARSEABLE_VERDICTS = frozenset((_VERDICT_YES, _VERDICT_NO))
_MALFORMED_VERDICT_ERROR = "malformed verdict"
_MALFORMED_QUOTE_REASONING = "(quote not found in turn text)"


def _parse_vote_payload(raw: str) -> dict:
    """Extract the judge's JSON object from its raw reply."""
    text = raw.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        start = text.find("{")
        end = text.rfind("}") + 1
        if start == -1 or end <= start:
            raise ValueError("Judge produced no JSON object") from exc
        return json.loads(text[start:end])


def _coerce_verdict(verdict_field: object) -> JudgeVerdict | None:
    """Normalise a judge's verdict to YES or NO. Returns None on malformed input."""
    if not isinstance(verdict_field, str):
        return None
    upper = verdict_field.strip().upper()
    if upper in _PARSEABLE_VERDICTS:
        return upper  # type: ignore[return-value]
    return None


def _build_vote_from_payload(
    model_id: str,
    provider: str,
    payload: dict,
    turn_text: str,
    latency_ms: int,
) -> JudgeVote:
    """Turn a parsed judge payload into a :class:`JudgeVote`."""
    verdict = _coerce_verdict(payload.get("verdict"))
    reasoning = str(payload.get("reasoning") or "").strip()
    quote = str(payload.get("quote") or "").strip()
    if verdict is None:
        return JudgeVote(
            model_id=model_id,
            provider=provider,
            verdict=_VERDICT_ERROR,
            reasoning=reasoning,
            quote=quote,
            quote_verified=False,
            latency_ms=latency_ms,
            error=_MALFORMED_VERDICT_ERROR,
        )
    quote_ok = quote_matches(quote, turn_text)
    if verdict == _VERDICT_YES and not quote_ok:
        verdict = _VERDICT_NO
        reasoning = "{0} {1}".format(reasoning, _MALFORMED_QUOTE_REASONING).strip()
    return JudgeVote(
        model_id=model_id,
        provider=provider,
        verdict=verdict,
        reasoning=reasoning,
        quote=quote,
        quote_verified=quote_ok,
        latency_ms=latency_ms,
    )


def _error_vote(member: PanelMember, latency_ms: int, error: str) -> JudgeVote:
    """Build an ``ERROR`` vote with empty quote + reasoning."""
    return JudgeVote(
        model_id=member.model_id,
        provider=member.provider,
        verdict=_VERDICT_ERROR,
        reasoning="",
        quote="",
        quote_verified=False,
        latency_ms=latency_ms,
        error=error,
    )


# The verdict JSON itself is short, but reasoning-only judges (GPT-6 Astra /
# GPT-6.1 Sol, Claude Opus 5.5 / Sonnet 5.5) spend output tokens on thinking
# before it; a tight cap truncates them into empty bodies (ADR-0019).
_JUDGE_MAX_TOKENS = 4096
_JUDGE_TEMPERATURE: float = float(0)
_JSON_REMINDER = "\n\nReply in valid JSON only."

_SYSTEM_PROMPT = (
    "You are one of several independent witnesses evaluating a text-quest game transcript. "
    "Answer the yes/no question using ONLY the provided TURN TEXT. "
    "Do NOT invent, paraphrase, or embellish. "
    "Respond with a single JSON object on one line containing EXACTLY these fields:\n"
    '{"verdict": "YES" | "NO", "reasoning": "<one short sentence>", "quote": "<verbatim substring from TURN TEXT>"}\n'
    "Rules:\n"
    "- quote must be an EXACT substring of TURN TEXT (no paraphrasing, no ellipses).\n"
    '- If no supporting quote exists, return verdict NO and quote "".\n'
    "- Output JSON only — no markdown fences, no commentary outside the object."
)

_USER_TEMPLATE = (
    "SCENARIO BRIEF:\n{brief}\n\nQUESTION:\n{question}\n\nTURN TEXT:\n{turn_text}\n\nReply with the JSON object only."
)


@dataclass(frozen=True)
class JudgeCall:
    """One judge x one element dispatch."""

    spec: EvidencePromptSpec
    turn_text: str


def _elapsed_ms(start: float) -> int:
    """Return monotonic-clock elapsed milliseconds since ``start``."""
    return int((time.monotonic() - start) * 1000)


async def _send_judge_prompt(
    member: PanelMember,
    call: JudgeCall,
    cfg: Config,
    temperature: float,
    user_suffix: str = "",
) -> str:
    """Invoke the judge LLM and return its raw response body."""
    model_config = ModelConfig(
        provider=member.provider,
        model_id=member.model_id,
        temperature=temperature,
        max_tokens=_JUDGE_MAX_TOKENS,
    )
    client = create_llm_client(model_config, api_key=get_api_key_for_provider(member.provider, cfg))
    user_body = (
        _USER_TEMPLATE.format(
            brief=call.spec.scenario_brief,
            question=call.spec.question,
            turn_text=call.turn_text,
        )
        + user_suffix
    )
    response = await client.send_message(
        messages=[Message(role=Role.USER, body=user_body)],
        system_prompt=_SYSTEM_PROMPT,
        output_format=OutputFormat(response_format={"type": "json_object"}),
        temperature=temperature,
        max_tokens=_JUDGE_MAX_TOKENS,
    )
    return response.body


def _log_judge_failure(member: PanelMember, stage: str, exc: BaseException | None) -> None:
    """Emit a warning log identifying which judge failed and why."""
    logger.warning(
        "Benchmark judge {provider}/{model} failed during {stage}: {err_type}: {err}",
        provider=member.provider,
        model=member.model_id,
        stage=stage,
        err_type=type(exc).__name__,
        err=str(exc),
    )


def _try_parse_body(body: str) -> tuple[dict | None, Exception | None]:
    """Return ``(payload, None)`` on success or ``(None, exc)`` on any parse failure."""
    try:
        return _parse_vote_payload(body), None
    except ValueError as exc:
        return None, exc


async def _resample_once(
    member: PanelMember,
    call: JudgeCall,
    cfg: Config,
    temperature: float,
    start: float,
) -> tuple[dict | None, JudgeVote | None]:
    """Retry the judge prompt once; return ``(payload, None)`` on success or ``(None, error_vote)``."""
    try:
        retry_body = await _send_judge_prompt(member, call, cfg, temperature, user_suffix=_JSON_REMINDER)
    except Exception as send_exc:
        _log_judge_failure(member, "retry-send", send_exc)
        return None, _error_vote(member, _elapsed_ms(start), "parse error: unparseable judge response")
    payload, parse_exc = _try_parse_body(retry_body)
    if payload is None:
        _log_judge_failure(member, "retry-parse", parse_exc)
        record_judge_error(member.model_id, 2)
        return None, _error_vote(member, _elapsed_ms(start), "parse error: unparseable judge response on retry")
    return payload, None


async def run_judge(
    member: PanelMember,
    call: JudgeCall,
    *,
    cfg: Config,
    temperature: float = _JUDGE_TEMPERATURE,
) -> JudgeVote:
    """Dispatch one judge call and return its vote.

    On a JSON-parse failure the prompt is retried once with a reminder
    appended. ERROR is returned only when both attempts fail.
    """
    start = time.monotonic()
    try:
        body = await _send_judge_prompt(member, call, cfg, temperature)
    except Exception as send_exc:
        _log_judge_failure(member, "send", send_exc)
        return _error_vote(member, _elapsed_ms(start), "send error: {0}".format(send_exc))
    payload, parse_exc = _try_parse_body(body)
    if payload is None:
        _log_judge_failure(member, "parse", parse_exc)
        record_judge_error(member.model_id, 1)
        payload, error_vote = await _resample_once(member, call, cfg, temperature, start)
        if error_vote is not None:
            return error_vote
    assert payload is not None
    return _build_vote_from_payload(
        member.model_id,
        member.provider,
        payload,
        call.turn_text,
        _elapsed_ms(start),
    )
