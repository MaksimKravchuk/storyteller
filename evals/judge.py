"""Open-list LLM judge with verbatim speaker-scoped quote verification."""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from config import Config, get_api_key_for_provider, load_config, resolve_model_config
from defaults.models import AI_MODELS, ModelConfig
from llm.factory import create_llm_client
from llm.message import Message, OutputFormat, Role

# Default single-judge fallback order: OpenAI first so one subscription covers engine + judge.
DEFAULT_JUDGES: tuple[ModelConfig, ...] = (AI_MODELS.gpt6_astra, AI_MODELS.claude_sonnet)
ENV_JUDGE_MODELS = "EVAL_JUDGE_MODELS"
# Thinking/reasoning judges spend output tokens before emitting the verdict JSON (ADR-0019).
JUDGE_MAX_TOKENS = 4096
QUOTE_MIN_CHARS = 8
VERDICT_YES = "YES"
VERDICT_NO = "NO"
VERDICT_ERROR = "ERROR"
VERDICT_SPLIT = "SPLIT"

_MAJORITY_SCALE = 2
_SMART_PUNCTUATION = str.maketrans("\u2018\u2019\u201c\u201d\u2013\u2014", "''\"\"--")
_SYSTEM_PROMPT = (
    "You are an independent witness evaluating a text-quest game transcript. "
    "Answer the yes/no question using ONLY the provided TEXT. "
    "Reply with one JSON object with keys in this order: "
    '{"quote": "<verbatim substring from TEXT>", "reasoning": "<one short sentence>", "verdict": "YES" | "NO"}. '
    'Rules: quote must be an EXACT substring of TEXT; if none exists, return quote "" and verdict NO; '
    "output JSON only, no markdown fences."
)
_USER_TEMPLATE = "QUESTION:\n{question}\n\nTEXT:\n{turn_text}\n\nReply with the JSON object only."


@dataclass(frozen=True)
class Vote:
    model_id: str
    verdict: str
    quote: str = ""
    reasoning: str = ""


@dataclass(frozen=True)
class Judgment:
    verdict: str
    votes: tuple[Vote, ...]


def _resolve_named(cfg: Config, model_ids: Sequence[str]) -> list[tuple[ModelConfig, str]]:
    resolved: list[tuple[ModelConfig, str]] = []
    for raw_id in model_ids:
        model = resolve_model_config(raw_id.strip())
        api_key = get_api_key_for_provider(model.provider, cfg)
        if not api_key:
            raise RuntimeError("Missing API key for judge provider: {0}".format(model.provider))
        resolved.append((model, api_key))
    if not resolved:
        raise ValueError("At least one judge model is required")
    return resolved


def resolve_judges(
    cfg: Config,
    models: Sequence[str] | None = None,
) -> list[tuple[ModelConfig, str]]:
    """Resolve the exact list of judges to run (explicit list, ``EVAL_JUDGE_MODELS``, or 1 strong default)."""
    if models is not None:
        return _resolve_named(cfg, models)
    env_raw = os.environ.get(ENV_JUDGE_MODELS, "").strip()
    if env_raw:
        return _resolve_named(cfg, [part for part in env_raw.split(",") if part.strip()])
    for default_model in DEFAULT_JUDGES:
        default_key = get_api_key_for_provider(default_model.provider, cfg)
        if default_key:
            return [(default_model, default_key)]
    raise RuntimeError("No judge API key configured")


def _speaker_prefix(speaker: str) -> re.Pattern[str]:
    return re.compile(r"^\s*{0}\s+says(?:\s*\[[^\]]*\])?:\s*".format(re.escape(speaker)), re.IGNORECASE)


def speaker_corpus(turn_text: str, speaker: str | None) -> str:
    """Return spoken text from ``speaker``'s lines with the ``"{speaker} says:"`` prefix stripped."""
    if speaker is None:
        return turn_text
    prefix = _speaker_prefix(speaker)
    bodies: list[str] = []
    for line in turn_text.splitlines():
        if prefix.match(line):
            bodies.append(prefix.sub("", line))
    return "\n".join(bodies)


def _normalise(raw_text: str) -> str:
    return re.sub(r"\s+", " ", raw_text.translate(_SMART_PUNCTUATION).strip().lower())


def quote_matches(quote: str, corpus: str, speaker: str | None = None) -> bool:
    """Return True when ``quote`` (minus any speaker prefix) meets length floor and appears in ``corpus``."""
    cleaned = quote if speaker is None else _speaker_prefix(speaker).sub("", quote)
    if len(cleaned.strip()) < QUOTE_MIN_CHARS:
        return False
    return _normalise(cleaned) in _normalise(corpus)


def _extract_json(raw_reply: str) -> dict[str, Any] | None:
    trimmed = raw_reply.strip()
    start = trimmed.find("{")
    end = trimmed.rfind("}") + 1
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(trimmed[start:end])
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def parse_vote(
    model_id: str,
    raw_reply: str,
    allowed_corpus: str,
    *,
    speaker: str | None = None,
) -> Vote:
    """Parse one judge reply and downgrade YES to NO when its quote fails verification."""
    payload = _extract_json(raw_reply)
    if payload is None:
        return Vote(model_id=model_id, verdict=VERDICT_ERROR, reasoning="unparseable JSON")
    verdict = str(payload.get("verdict") or "").strip().upper()
    if verdict not in {VERDICT_YES, VERDICT_NO}:
        return Vote(model_id=model_id, verdict=VERDICT_ERROR, reasoning="malformed verdict")
    quote = str(payload.get("quote") or "").strip()
    reasoning = str(payload.get("reasoning") or "").strip()
    if verdict == VERDICT_YES and not quote_matches(quote, allowed_corpus, speaker=speaker):
        verdict = VERDICT_NO
        reasoning = "{0} (quote not verified)".format(reasoning).strip()
    return Vote(model_id=model_id, verdict=verdict, quote=quote, reasoning=reasoning)


def aggregate_votes(votes: Sequence[Vote]) -> Judgment:
    """Collapse 1 or more votes into YES / NO / SPLIT / ERROR."""
    valid = [vote for vote in votes if vote.verdict in {VERDICT_YES, VERDICT_NO}]
    yes_count = sum(1 for vote in valid if vote.verdict == VERDICT_YES)
    valid_count = len(valid)
    if valid_count == 0:
        verdict = VERDICT_ERROR
    elif yes_count * _MAJORITY_SCALE > valid_count:
        verdict = VERDICT_YES
    elif yes_count * _MAJORITY_SCALE < valid_count:
        verdict = VERDICT_NO
    else:
        verdict = VERDICT_SPLIT
    return Judgment(verdict=verdict, votes=tuple(votes))


async def _call_judge(model: ModelConfig, api_key: str, user_body: str) -> str:
    judge_config = ModelConfig(provider=model.provider, model_id=model.model_id, max_tokens=JUDGE_MAX_TOKENS)
    client = create_llm_client(judge_config, api_key=api_key)
    response = await client.send_message(
        messages=[Message(role=Role.USER, body=user_body)],
        system_prompt=_SYSTEM_PROMPT,
        output_format=OutputFormat(response_format={"type": "json_object"}),
        max_tokens=JUDGE_MAX_TOKENS,
    )
    return response.body


async def _poll_one(
    target: tuple[ModelConfig, str],
    user_body: str,
    allowed_corpus: str,
    speaker: str | None,
) -> Vote:
    model, api_key = target
    try:
        reply = await _call_judge(model, api_key, user_body)
    except Exception as exc:
        return Vote(model_id=model.model_id, verdict=VERDICT_ERROR, reasoning=str(exc))
    return parse_vote(model.model_id, reply, allowed_corpus, speaker=speaker)


def _missing_speaker_judgment(speaker: str) -> Judgment:
    reason = "no lines found for speaker: {0}".format(speaker)
    vote = Vote(model_id="judge", verdict=VERDICT_ERROR, reasoning=reason)
    return Judgment(verdict=VERDICT_ERROR, votes=(vote,))


async def judge(
    turn_text: str,
    question: str,
    *,
    speaker: str | None = None,
    models: Sequence[str] | None = None,
    cfg: Config | None = None,
) -> Judgment:
    """Poll the configured judge model(s) and verify verbatim quotes (scoped to ``speaker`` if given)."""
    allowed_corpus = speaker_corpus(turn_text, speaker)
    if speaker is not None and not allowed_corpus.strip():
        return _missing_speaker_judgment(speaker)
    judges = resolve_judges(cfg or load_config(), models=models)
    user_body = _USER_TEMPLATE.format(question=question, turn_text=turn_text)
    calls = [_poll_one(target, user_body, allowed_corpus, speaker) for target in judges]
    return aggregate_votes(await asyncio.gather(*calls))
