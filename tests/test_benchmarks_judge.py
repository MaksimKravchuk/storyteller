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
from tests._benchmark_helpers import _cfg, _turn
from tests._llm_stubs import ANTHROPIC_CTOR, OPENAI_CTOR, install_anthropic_sdk_mock, install_openai_sdk_mock

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


# --- judge -----------------------------------------------------------------
# Unit tests for :mod:`benchmarks.harness.judge` — quote + verdict logic.


_SMART_TURN = (
    "Brutus shifts from watching to acting just enough to startle Marcus; the concealed "
    "pugio is drawn only partway, and the room\u2019s attention turns toward the tense exchange."
)
_SCARRED_TURN = "The scarred guard was struck down by a thrown stool in the brawl."


@allure.story("Quote verification")
@allure.title("quote_matches: {scenario}")
@pytest.mark.parametrize(
    ("scenario", "quote", "turn_text", "expected"),
    [
        pytest.param(
            "rejects empty quotes so YES with no citation never scores", "", "anything at all", False, id="empty"
        ),
        pytest.param(
            "rejects trivially short quotes below the minimum character budget",
            "x" * (judge.QUOTE_MATCH_MIN_CHARS - 1),
            "{0} and more content".format("x" * (judge.QUOTE_MATCH_MIN_CHARS - 1)),
            False,
            id="short",
        ),
        pytest.param(
            "accepts a verbatim substring of the turn text",
            "stolen wheat loaf",
            "Marcus leans on his stall and mutters about the stolen wheat loaf.",
            True,
            id="verbatim",
        ),
        pytest.param(
            "is case-insensitive and forgives whitespace collapsing and newlines",
            "  leans\nON  his STALL  ",
            "Marcus\tleans on his stall.",
            True,
            id="normalisation",
        ),
        pytest.param(
            "rejects a quote that does not appear in the turn text",
            "I suspect Gaius!",
            "Marcus scowls and changes the subject.",
            False,
            id="hallucinated",
        ),
        pytest.param(
            "rejects a mostly-hallucinated quote that is not a substring of the corpus",
            "The scarred guard was struck and killed by the spear thrust from behind",
            _SCARRED_TURN,
            False,
            id="partial-overlap",
        ),
        pytest.param(
            "folds Unicode smart quotes to their ASCII equivalents",
            _SMART_TURN.replace("\u2019", "'"),
            _SMART_TURN,
            True,
            id="smart-quotes",
        ),
        pytest.param(
            "folds em-dashes in the corpus against a judge that used ASCII hyphens",
            "Gaius-the scarred one by the fountain-stops mid-stride and glares",
            "Gaius\u2014the scarred one by the fountain\u2014stops mid-stride and glares.",
            True,
            id="em-dash",
        ),
    ],
)
def test_quote_matches(scenario, quote, turn_text, expected):
    assert judge.quote_matches(quote, turn_text) is expected


@allure.story("Verdict parsing")
@allure.title("_coerce_verdict maps {raw!r} to {expected!r}")
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("YES", "YES"),
        (" yes ", "YES"),
        ("Yes", "YES"),
        ("NO", "NO"),
        (" no ", "NO"),
        ("maybe", None),
        ("", None),
        ("yes, but", None),
        (None, None),
        (42, None),
        ({"verdict": "YES"}, None),
    ],
)
def test_coerce_verdict(raw, expected):
    assert judge._coerce_verdict(raw) == expected


@allure.story("Judge payload parsing")
class TestPayloadParsing:
    @allure.title("_parse_vote_payload decodes a strict JSON object emitted on a single line")
    def test_strict_json_parse(self):
        raw = '{"verdict": "YES", "reasoning": "ok", "quote": "hello world verbatim"}'

        payload = judge._parse_vote_payload(raw)

        assert payload["verdict"] == "YES"
        assert payload["quote"] == "hello world verbatim"

    @allure.title("_parse_vote_payload extracts the JSON object even when wrapped in markdown fences or chatter")
    def test_fenced_json_recovered(self):
        raw = 'Sure — here is my response:\n```json\n{"verdict": "NO", "reasoning": "nope", "quote": ""}\n```\n'

        payload = judge._parse_vote_payload(raw)

        assert payload["verdict"] == "NO"
        assert payload["quote"] == ""

    @allure.title("_parse_vote_payload raises ValueError when no JSON object can be recovered from the reply")
    def test_missing_object_raises(self):
        with pytest.raises(ValueError):
            judge._parse_vote_payload("no json here, just prose")


@allure.story("Vote construction")
class TestVoteConstruction:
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

    @allure.title("_build_vote_from_payload surfaces malformed verdicts as ERROR rather than silently scoring them NO")
    def test_malformed_verdict_becomes_error(self):
        payload = {"verdict": "MAYBE", "reasoning": "hedging", "quote": ""}

        vote = judge._build_vote_from_payload("opus", "anthropic", payload, "any text", latency_ms=7)

        assert vote.verdict == "ERROR"
        assert vote.error == "malformed verdict"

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
        _turn(0, "greet Marcus", greeting, "The baker waves."),
        _turn(1, "ask about the loaf", recall, "Marcus recalls the theft."),
    ]


@allure.story("Turn text excerpt")
class TestTurnTextExcerpt:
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

    @allure.title("turn_text_for_spec truncates excerpts beyond the budget with a visible marker")
    def test_excerpt_truncated_for_huge_turns(self):
        huge_narration = "x" * 8000
        huge = TurnOutputs(dialogue=[])
        turn = _turn(0, "look", huge, huge_narration)
        spec = EvidencePromptSpec(scenario_brief="b", question="q", evidence_turn=0)

        text = judge.turn_text_for_spec(spec, [turn])

        assert len(text) < len(huge_narration) + 200
        assert "excerpt truncated" in text


def _panel_member() -> PanelMember:
    return PanelMember(provider="openai", model_id="gpt-5.4-mini")


def _judge_call(turn_text: str = "a long turn text with the stolen wheat loaf in it") -> judge.JudgeCall:
    spec = EvidencePromptSpec(scenario_brief="b", question="q", evidence_turn=0)
    return judge.JudgeCall(spec=spec, turn_text=turn_text)


@allure.story("Judge dispatch")
@pytest.mark.asyncio
class TestRunJudge:
    @allure.title("run_judge surfaces LLM send failures as ERROR votes tagged with a send-error reason")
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
    sdk_class, create_mock = install_openai_sdk_mock()
    with patch(OPENAI_CTOR, sdk_class):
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
    sdk_class, create_mock = install_anthropic_sdk_mock()
    with patch(ANTHROPIC_CTOR, sdk_class):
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


@allure.story("Judge retry")
@pytest.mark.asyncio
class TestJudgeRetry:
    @allure.title("run_judge succeeds when first attempt fails but retry returns valid JSON")
    async def test_retry_succeeds_on_second_attempt(self):
        good_body = '{"verdict": "YES", "reasoning": "found it", "quote": "stolen wheat loaf"}'
        mock = AsyncMock(side_effect=["not json at all", good_body])
        reset_counters()
        with patch("benchmarks.harness.judge._send_judge_prompt", new=mock):
            vote = await judge.run_judge(_panel_member(), _judge_call(), cfg=_cfg())

        assert vote.verdict == "YES"
        assert vote.quote == "stolen wheat loaf"
        assert vote.error is None
        assert mock.call_count == 2
        counts = snapshot_counters()
        assert counts.get(("gpt-5.4-mini", "judge_error"), 0) == 1

    @allure.title("run_judge records judge_error twice when both attempts produce malformed JSON")
    async def test_both_attempts_malformed_records_two_errors(self):
        mock = AsyncMock(return_value="not json")
        reset_counters()
        with patch("benchmarks.harness.judge._send_judge_prompt", new=mock):
            vote = await judge.run_judge(_panel_member(), _judge_call(), cfg=_cfg())

        assert vote.verdict == "ERROR"
        assert vote.error is not None
        assert "parse error" in vote.error
        assert mock.call_count == 2
        counts = snapshot_counters()
        assert counts.get(("gpt-5.4-mini", "judge_error"), 0) == 2

    @allure.title("run_judge happy path calls prompt once and records no judge errors")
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
