"""Benchmark judge calls: quote matching, vote parsing, reasoning-model requests and retry."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import allure
import pytest

from benchmarks.harness import judge
from benchmarks.harness.types import CapturedTurn, EvidencePromptSpec, PanelMember
from cast._reliability_metrics import reset_counters, snapshot_counters
from cast.schemas.turn_outputs import DialogueEntry, NPCTurnEntry, TurnOutputs
from config import Config
from tests import test_anthropic_client, test_openai_client
from tests._benchmark_helpers import _cfg

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


# --- judge -----------------------------------------------------------------
# Unit tests for :mod:`benchmarks.harness.judge` — quote + verdict logic.


def _turn(index: int, player_action: str, narration: str, outputs: TurnOutputs) -> CapturedTurn:
    """Build a :class:`CapturedTurn` with zero latency — deterministic for tests."""
    return CapturedTurn(
        index=index,
        player_action=player_action,
        narration=narration,
        turn_outputs=outputs,
        duration_ms=0,
    )


class TestQuoteMatching:
    @allure.story("Quote verification")
    @allure.title("quote_matches rejects empty quotes so YES with no citation never scores")
    def test_empty_quote_rejected(self):
        assert not judge.quote_matches("", "anything at all in the turn text")

    @allure.story("Quote verification")
    @allure.title("quote_matches rejects trivially short quotes below the minimum character budget")
    def test_short_quote_rejected(self):
        short = "x" * (judge.QUOTE_MATCH_MIN_CHARS - 1)

        assert not judge.quote_matches(short, "{0} and more content".format(short))

    @allure.story("Quote verification")
    @allure.title("quote_matches accepts a verbatim substring of the turn text")
    def test_verbatim_substring_accepted(self):
        turn_text = "Marcus leans on his stall and mutters about the stolen wheat loaf."

        assert judge.quote_matches("stolen wheat loaf", turn_text)

    @allure.story("Quote verification")
    @allure.title("quote_matches is case-insensitive and forgives whitespace collapsing")
    def test_normalisation_forgives_case_and_whitespace(self):
        turn_text = "Marcus\tleans on his stall."

        assert judge.quote_matches("leans ON  his STALL", turn_text)

    @allure.story("Quote verification")
    @allure.title("quote_matches normalises newlines and leading/trailing whitespace in the quote")
    def test_normalisation_handles_newlines_and_surrounding_whitespace(self):
        turn_text = "Marcus leans on his stall."

        assert judge.quote_matches("  leans\non\nhis stall  ", turn_text)

    @allure.story("Quote verification")
    @allure.title("quote_matches rejects a quote that does not appear in the turn text")
    def test_hallucinated_quote_rejected(self):
        turn_text = "Marcus scowls and changes the subject."

        assert not judge.quote_matches("I suspect Gaius!", turn_text)

    @allure.story("Quote verification")
    @allure.title("quote_matches rejects a mostly-hallucinated quote that is not a substring of the corpus")
    def test_partial_overlap_rejects_mostly_hallucinated_quote(self):
        turn_text = "The scarred guard was struck down by a thrown stool in the brawl."
        quote = "The scarred guard was struck and killed by the spear thrust from behind"

        assert not judge.quote_matches(quote, turn_text)

    @allure.story("Quote verification")
    @allure.title("quote_matches folds Unicode smart quotes and dashes to their ASCII equivalents")
    def test_smart_punctuation_folded_to_ascii(self):
        turn_text = (
            "Brutus shifts from watching to acting just enough to startle Marcus; the concealed "
            "pugio is drawn only partway, and the room\u2019s attention turns toward the tense exchange."
        )
        quote = (
            "Brutus shifts from watching to acting just enough to startle Marcus; the concealed "
            "pugio is drawn only partway, and the room's attention turns toward the tense exchange."
        )

        assert judge.quote_matches(quote, turn_text)

    @allure.story("Quote verification")
    @allure.title("quote_matches folds em-dashes in the corpus against a judge that used ASCII hyphens")
    def test_em_dash_folded_to_ascii(self):
        turn_text = "Gaius\u2014the scarred one by the fountain\u2014stops mid-stride and glares."
        quote = "Gaius-the scarred one by the fountain-stops mid-stride and glares"

        assert judge.quote_matches(quote, turn_text)


class TestVerdictCoercion:
    @allure.story("Verdict parsing")
    @allure.title("_coerce_verdict normalises a YES string regardless of whitespace or case")
    def test_yes_normalised(self):
        assert judge._coerce_verdict("YES") == "YES"
        assert judge._coerce_verdict(" yes ") == "YES"
        assert judge._coerce_verdict("Yes") == "YES"

    @allure.story("Verdict parsing")
    @allure.title("_coerce_verdict preserves NO verdicts regardless of whitespace or case")
    def test_no_preserved(self):
        assert judge._coerce_verdict("NO") == "NO"
        assert judge._coerce_verdict(" no ") == "NO"

    @allure.story("Verdict parsing")
    @allure.title("_coerce_verdict returns None for off-menu strings so they surface as ERROR abstentions")
    def test_off_menu_string_returns_none(self):
        assert judge._coerce_verdict("maybe") is None
        assert judge._coerce_verdict("") is None
        assert judge._coerce_verdict("yes, but") is None

    @allure.story("Verdict parsing")
    @allure.title("_coerce_verdict returns None for non-string verdicts (numbers, dicts, None)")
    def test_non_string_returns_none(self):
        assert judge._coerce_verdict(None) is None
        assert judge._coerce_verdict(42) is None
        assert judge._coerce_verdict({"verdict": "YES"}) is None


class TestPayloadParsing:
    @allure.story("Judge payload parsing")
    @allure.title("_parse_vote_payload decodes a strict JSON object emitted on a single line")
    def test_strict_json_parse(self):
        raw = '{"verdict": "YES", "reasoning": "ok", "quote": "hello world verbatim"}'

        payload = judge._parse_vote_payload(raw)

        assert payload["verdict"] == "YES"
        assert payload["quote"] == "hello world verbatim"

    @allure.story("Judge payload parsing")
    @allure.title("_parse_vote_payload extracts the JSON object even when wrapped in markdown fences or chatter")
    def test_fenced_json_recovered(self):
        raw = 'Sure — here is my response:\n```json\n{"verdict": "NO", "reasoning": "nope", "quote": ""}\n```\n'

        payload = judge._parse_vote_payload(raw)

        assert payload["verdict"] == "NO"
        assert payload["quote"] == ""

    @allure.story("Judge payload parsing")
    @allure.title("_parse_vote_payload raises ValueError when no JSON object can be recovered from the reply")
    def test_missing_object_raises(self):
        with pytest.raises(ValueError):
            judge._parse_vote_payload("no json here, just prose")


class TestVoteConstruction:
    @allure.story("Vote construction")
    @allure.title("_build_vote_from_payload keeps YES and marks the quote verified when the citation is genuine")
    def test_yes_with_good_quote_stays_yes(self):
        turn_text = "Marcus mutters: the stolen wheat loaf was still warm when it vanished."
        payload = {
            "verdict": "YES",
            "reasoning": "direct mention",
            "quote": "stolen wheat loaf",
        }

        vote = judge._build_vote_from_payload("opus", "anthropic", payload, turn_text, latency_ms=10)

        assert vote.verdict == "YES"
        assert vote.quote_verified is True
        assert vote.reasoning == "direct mention"

    @allure.story("Vote construction")
    @allure.title("_build_vote_from_payload downgrades YES to NO when the cited quote is hallucinated")
    def test_yes_with_hallucinated_quote_becomes_no(self):
        turn_text = "Marcus changes the subject."
        payload = {
            "verdict": "YES",
            "reasoning": "he mentions the loaf",
            "quote": "I suspect Gaius by the fountain",
        }

        vote = judge._build_vote_from_payload("opus", "anthropic", payload, turn_text, latency_ms=10)

        assert vote.verdict == "NO"
        assert vote.quote_verified is False
        assert "quote not found" in vote.reasoning

    @allure.story("Vote construction")
    @allure.title("_build_vote_from_payload downgrades YES to NO when the cited quote is too short to verify")
    def test_yes_with_short_quote_becomes_no(self):
        turn_text = "Marcus cheats."
        payload = {"verdict": "YES", "reasoning": "brief", "quote": "he"}

        vote = judge._build_vote_from_payload("opus", "anthropic", payload, turn_text, latency_ms=10)

        assert vote.verdict == "NO"
        assert vote.quote_verified is False

    @allure.story("Vote construction")
    @allure.title("_build_vote_from_payload preserves NO verdicts unchanged regardless of quote validity")
    def test_no_verdict_preserved(self):
        turn_text = "Marcus is silent."
        payload = {
            "verdict": "NO",
            "reasoning": "no mention",
            "quote": "",
        }

        vote = judge._build_vote_from_payload("haiku", "anthropic", payload, turn_text, latency_ms=5)

        assert vote.verdict == "NO"
        assert vote.quote_verified is False

    @allure.story("Vote construction")
    @allure.title("_build_vote_from_payload surfaces malformed verdicts as ERROR rather than silently scoring them NO")
    def test_malformed_verdict_becomes_error(self):
        payload = {"verdict": "MAYBE", "reasoning": "hedging", "quote": ""}

        vote = judge._build_vote_from_payload("opus", "anthropic", payload, "any text", latency_ms=7)

        assert vote.verdict == "ERROR"
        assert vote.error == "malformed verdict"

    @allure.story("Vote construction")
    @allure.title("_build_vote_from_payload coerces non-string reasoning/quote fields to empty strings")
    def test_non_string_reasoning_and_quote_coerced(self):
        payload: dict = {"verdict": "NO", "reasoning": None, "quote": 42}

        vote = judge._build_vote_from_payload("opus", "anthropic", payload, "any text", latency_ms=7)

        assert vote.reasoning == ""
        assert vote.quote == "42"


def _captured_turn_pair() -> list[CapturedTurn]:
    """Two-turn fixture — a greeting and a recall turn — used across tests."""
    greeting = TurnOutputs(
        dialogue=[DialogueEntry(npc_name="Marcus", response="Good morning!")],
    )
    recall = TurnOutputs(
        dialogue=[
            DialogueEntry(
                npc_name="Marcus",
                response="Yes — the stolen wheat loaf I spoke of yesterday.",
            ),
        ],
        npc_turns=[NPCTurnEntry(npc_name="Marcus", action="shrugs", action_type="IDLE")],
    )
    return [
        _turn(0, "greet Marcus", "The baker waves.", greeting),
        _turn(1, "ask about the loaf", "Marcus recalls the theft.", recall),
    ]


class TestTurnTextExcerpt:
    @allure.story("Turn text excerpt")
    @allure.title("turn_text_for_spec narrows the excerpt to the pinned turn when evidence_turn is set")
    def test_evidence_turn_pinned(self):
        spec = EvidencePromptSpec(
            scenario_brief="brief",
            question="Does Marcus mention the loaf?",
            evidence_turn=1,
        )

        text = judge.turn_text_for_spec(spec, _captured_turn_pair())

        assert "--- TURN 1 ---" in text
        assert "--- TURN 0 ---" not in text
        assert "stolen wheat loaf" in text

    @allure.story("Turn text excerpt")
    @allure.title("turn_text_for_spec concatenates every captured turn when evidence_turn is None")
    def test_all_turns_when_unpinned(self):
        spec = EvidencePromptSpec(
            scenario_brief="brief",
            question="Does Marcus mention the loaf?",
            evidence_turn=None,
        )

        text = judge.turn_text_for_spec(spec, _captured_turn_pair())

        assert "--- TURN 0 ---" in text
        assert "--- TURN 1 ---" in text
        assert "Good morning!" in text
        assert "stolen wheat loaf" in text

    @allure.story("Turn text excerpt")
    @allure.title("turn_text_for_spec renders dialogue, npc_turns, and narration so judges can quote from any layer")
    def test_excerpt_covers_every_layer(self):
        spec = EvidencePromptSpec(
            scenario_brief="brief",
            question="Does Marcus say anything?",
            evidence_turn=1,
        )

        text = judge.turn_text_for_spec(spec, _captured_turn_pair())

        assert "Marcus says" in text
        assert "[IDLE]" in text
        assert "NARRATION: Marcus recalls the theft." in text

    @allure.story("Turn text excerpt")
    @allure.title("turn_text_for_spec truncates excerpts beyond the budget with a visible marker")
    def test_excerpt_truncated_for_huge_turns(self):
        huge_narration = "x" * 8000
        huge = TurnOutputs(dialogue=[])
        turn = _turn(0, "look", huge_narration, huge)
        spec = EvidencePromptSpec(scenario_brief="b", question="q", evidence_turn=0)

        text = judge.turn_text_for_spec(spec, [turn])

        assert len(text) < len(huge_narration) + 200
        assert "excerpt truncated" in text


def _panel_member() -> PanelMember:
    return PanelMember(provider="openai", model_id="gpt-5.4-mini")


def _judge_call(turn_text: str = "a long turn text with the stolen wheat loaf in it") -> judge.JudgeCall:
    spec = EvidencePromptSpec(scenario_brief="b", question="q", evidence_turn=0)
    return judge.JudgeCall(spec=spec, turn_text=turn_text)


class TestRunJudge:
    @allure.story("Judge dispatch")
    @allure.title("run_judge returns a parsed JudgeVote for a well-formed LLM response")
    @pytest.mark.asyncio
    async def test_happy_path_returns_vote(self):
        body = '{"verdict": "YES", "reasoning": "cited", "quote": "stolen wheat loaf"}'
        with patch(
            "benchmarks.harness.judge._send_judge_prompt",
            new=AsyncMock(return_value=body),
        ):
            vote = await judge.run_judge(_panel_member(), _judge_call(), cfg=_cfg())

        assert vote.verdict == "YES"
        assert vote.quote == "stolen wheat loaf"
        assert vote.error is None

    @allure.story("Judge dispatch")
    @allure.title("run_judge surfaces LLM send failures as ERROR votes tagged with a send-error reason")
    @pytest.mark.asyncio
    async def test_send_failure_becomes_error_vote(self):
        with patch(
            "benchmarks.harness.judge._send_judge_prompt",
            new=AsyncMock(side_effect=RuntimeError("connection refused")),
        ):
            vote = await judge.run_judge(_panel_member(), _judge_call(), cfg=_cfg())

        assert vote.verdict == "ERROR"
        assert vote.error is not None
        assert "send error" in vote.error
        assert "connection refused" in vote.error

    @allure.story("Judge dispatch")
    @allure.title("run_judge retries once on parse failure; both fail → ERROR, mock called twice")
    @pytest.mark.asyncio
    async def test_parse_failure_becomes_error_vote(self):
        mock = AsyncMock(return_value="nothing structured here")
        with patch("benchmarks.harness.judge._send_judge_prompt", new=mock):
            vote = await judge.run_judge(_panel_member(), _judge_call(), cfg=_cfg())

        assert vote.verdict == "ERROR"
        assert vote.error is not None
        assert "parse error" in vote.error
        assert mock.call_count == 2


# --- judge_reasoning -------------------------------------------------------
# Consumer-seam tests: reasoning-only judges reach the provider SDK with a valid request.


_MIN_REASONING_HEADROOM = 4096


def _reasoning_judge_call() -> judge.JudgeCall:
    spec = EvidencePromptSpec(scenario_brief="b", question="q", evidence_turn=0)
    return judge.JudgeCall(spec=spec, turn_text="turn text")


def _reasoning_cfg() -> Config:
    return Config(openai_api_key="sk-test", anthropic_api_key="sk-ant-test")


@allure.story("Reasoning judges")
@allure.title("A GPT-6.1 Sol judge call sends low reasoning, no temperature, and room for reasoning tokens")
@pytest.mark.asyncio
async def test_sol_judge_request_is_valid_for_a_reasoning_model() -> None:
    sdk_class, create_mock = test_openai_client._install_sdk_mock()
    with patch(test_openai_client._OPENAI_CTOR, sdk_class):
        await judge._send_judge_prompt(
            PanelMember(provider="openai", model_id="gpt-6.1-sol"),
            _reasoning_judge_call(),
            _reasoning_cfg(),
            0,
        )
    kwargs = create_mock.call_args.kwargs
    assert kwargs["reasoning_effort"] == "low"
    assert "temperature" not in kwargs
    assert kwargs["max_completion_tokens"] >= _MIN_REASONING_HEADROOM


@allure.story("Reasoning judges")
@allure.title("A Claude Opus 5.5 judge call sends low effort, no temperature, and room for thinking tokens")
@pytest.mark.asyncio
async def test_opus_judge_request_is_valid_for_a_thinking_model() -> None:
    sdk_class, create_mock = test_anthropic_client._install_sdk_mock()
    with patch(test_anthropic_client._ANTHROPIC_CTOR, sdk_class):
        await judge._send_judge_prompt(
            PanelMember(provider="anthropic", model_id="claude-opus-5-5"),
            _reasoning_judge_call(),
            _reasoning_cfg(),
            0,
        )
    kwargs = create_mock.call_args.kwargs
    assert kwargs["output_config"] == {"effort": "low"}
    assert "temperature" not in kwargs
    assert kwargs["max_tokens"] >= _MIN_REASONING_HEADROOM


# --- judge_retry -----------------------------------------------------------
# Retry and reliability-metering tests for :mod:`benchmarks.harness.judge`.


class TestJudgeRetry:
    @allure.story("Judge retry")
    @allure.title("run_judge succeeds when first attempt fails but retry returns valid JSON")
    @pytest.mark.asyncio
    async def test_retry_succeeds_on_second_attempt(self):
        good_body = '{"verdict": "YES", "reasoning": "found it", "quote": "stolen wheat loaf"}'
        mock = AsyncMock(side_effect=["not json at all", good_body])
        reset_counters()
        with patch("benchmarks.harness.judge._send_judge_prompt", new=mock):
            vote = await judge.run_judge(_panel_member(), _judge_call(), cfg=_cfg())

        assert vote.verdict == "YES"
        assert vote.error is None
        assert mock.call_count == 2
        counts = snapshot_counters()
        assert counts.get(("gpt-5.4-mini", "judge_error"), 0) == 1

    @allure.story("Judge retry")
    @allure.title("run_judge records judge_error twice when both attempts produce malformed JSON")
    @pytest.mark.asyncio
    async def test_both_attempts_malformed_records_two_errors(self):
        mock = AsyncMock(return_value="not json")
        reset_counters()
        with patch("benchmarks.harness.judge._send_judge_prompt", new=mock):
            vote = await judge.run_judge(_panel_member(), _judge_call(), cfg=_cfg())

        assert vote.verdict == "ERROR"
        assert mock.call_count == 2
        counts = snapshot_counters()
        assert counts.get(("gpt-5.4-mini", "judge_error"), 0) == 2

    @allure.story("Judge retry")
    @allure.title("run_judge happy path calls prompt once and records no judge errors")
    @pytest.mark.asyncio
    async def test_happy_path_no_retry_no_error_recorded(self):
        body = '{"verdict": "NO", "reasoning": "not found", "quote": ""}'
        mock = AsyncMock(return_value=body)
        reset_counters()
        with patch("benchmarks.harness.judge._send_judge_prompt", new=mock):
            vote = await judge.run_judge(_panel_member(), _judge_call(), cfg=_cfg())

        assert vote.verdict == "NO"
        assert mock.call_count == 1
        counts = snapshot_counters()
        assert counts.get(("gpt-5.4-mini", "judge_error"), 0) == 0
