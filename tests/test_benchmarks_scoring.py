"""Benchmark panel assembly, prose-quality elements and scenario scoring."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import allure
import pytest

from benchmarks.harness.panel import (
    DEFAULT_MAX_JUDGES,
    DEFAULT_ROSTER,
    _candidate_matches_override,
    _resolve_roster,
    assemble_panel,
)
from benchmarks.harness.prose_quality import no_action_repetition, no_cliches, no_invented_inner_states, no_purple_prose
from benchmarks.harness.scoring import (
    _aggregate_verdict,
    _evidence_awarded,
    score_deterministic_element,
    score_evidence_element,
    score_scenario,
)
from benchmarks.harness.types import (
    KIND_DETERMINISTIC,
    KIND_EVIDENCE_LLM,
    DeterministicResult,
    Element,
    EvidencePromptSpec,
    JudgeVote,
    PanelMember,
)
from benchmarks.scenarios.escalation_guard_assault import ELEMENTS
from config import Config
from tests._benchmark_helpers import _cfg

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


# --- panel -----------------------------------------------------------------
# Unit tests for :mod:`benchmarks.harness.panel` — witness panel assembly.


def _cfg_with_keys(*, openai: str | None, anthropic: str | None) -> Config:
    """Build a :class:`Config` with only the api-key fields set explicitly."""
    return Config(openai_api_key=openai, anthropic_api_key=anthropic)


class TestPanelAssembly:
    @allure.story("Key-based filtering")
    @allure.title("assemble_panel selects every roster entry when both api keys are present")
    def test_full_panel_when_all_keys_present(self):
        assembly = assemble_panel(_cfg_with_keys(openai="sk-x", anthropic="sk-y"))

        assert len(assembly.members) == DEFAULT_MAX_JUDGES
        assert not assembly.skipped
        for member, candidate in zip(assembly.members, DEFAULT_ROSTER):
            assert member.provider == candidate.config.provider
            assert member.model_id == candidate.config.model_id

    @allure.story("Key-based filtering")
    @allure.title("assemble_panel drops anthropic candidates and records a skip reason when no anthropic key is set")
    def test_missing_anthropic_key_drops_anthropic_candidates(self):
        assembly = assemble_panel(_cfg_with_keys(openai="sk-x", anthropic=None))

        assert all(m.provider == "openai" for m in assembly.members)
        skipped_providers = {skip.provider for skip in assembly.skipped}
        assert skipped_providers == {"anthropic"}
        assert all(skip.reason == "no anthropic api key" for skip in assembly.skipped)

    @allure.story("Key-based filtering")
    @allure.title("assemble_panel drops openai candidates and records a skip reason when no openai key is set")
    def test_missing_openai_key_drops_openai_candidates(self):
        assembly = assemble_panel(_cfg_with_keys(openai=None, anthropic="sk-y"))

        assert all(m.provider == "anthropic" for m in assembly.members)
        skipped_providers = {skip.provider for skip in assembly.skipped}
        assert skipped_providers == {"openai"}

    @allure.story("Key-based filtering")
    @allure.title("assemble_panel returns an empty panel and skips every candidate when no api keys are configured")
    def test_no_keys_produces_empty_panel(self):
        assembly = assemble_panel(_cfg_with_keys(openai=None, anthropic=None))

        assert assembly.members == []
        assert len(assembly.skipped) == len(DEFAULT_ROSTER)

    @allure.story("Panel size capping")
    @allure.title("assemble_panel honours max_judges by stopping selection after the cap and flagging the remainder")
    def test_max_judges_caps_panel_and_flags_remainder(self):
        assembly = assemble_panel(
            _cfg_with_keys(openai="sk-x", anthropic="sk-y"),
            max_judges=2,
        )

        assert len(assembly.members) == 2
        reasons = {skip.reason for skip in assembly.skipped}
        assert reasons == {"panel cap reached (max_judges=2)"}
        assert len(assembly.skipped) == len(DEFAULT_ROSTER) - 2


class TestPanelOverrides:
    @allure.story("Judge overrides")
    @allure.title("_candidate_matches_override matches by alias case-insensitively")
    def test_match_by_alias_case_insensitive(self):
        opus = DEFAULT_ROSTER[0]

        assert _candidate_matches_override(opus, "opus")
        assert _candidate_matches_override(opus, "OPUS")
        assert _candidate_matches_override(opus, "  Opus  ")

    @allure.story("Judge overrides")
    @allure.title("_candidate_matches_override matches by the underlying model_id case-insensitively")
    def test_match_by_model_id_case_insensitive(self):
        opus = DEFAULT_ROSTER[0]

        assert _candidate_matches_override(opus, opus.config.model_id)
        assert _candidate_matches_override(opus, opus.config.model_id.upper())

    @allure.story("Default roster")
    @allure.title("The default judge roster uses the current Claude and GPT model generation")
    def test_default_roster_uses_current_models(self):
        assert [candidate.config.model_id for candidate in DEFAULT_ROSTER] == [
            "claude-opus-5-5",
            "claude-sonnet-5-5",
            "claude-haiku-4-5",
            "gpt-6-astra",
            "gpt-6.1-sol",
            "gpt-6-luna",
        ]

    @allure.story("Judge overrides")
    @allure.title("_resolve_roster returns the default roster when overrides are empty")
    def test_resolve_roster_default_when_no_overrides(self):
        assert _resolve_roster(None) == list(DEFAULT_ROSTER)
        assert _resolve_roster([]) == list(DEFAULT_ROSTER)

    @allure.story("Judge overrides")
    @allure.title("_resolve_roster preserves user-supplied override order and returns only the requested candidates")
    def test_resolve_roster_with_overrides_preserves_order(self):
        resolved = _resolve_roster(["gpt-6-astra", "opus"])

        assert len(resolved) == 2
        assert resolved[0].alias == "gpt-6-astra"
        assert resolved[1].alias == "opus"

    @allure.story("Judge overrides")
    @allure.title("_resolve_roster raises ValueError on an unknown override so typos do not silently shrink the panel")
    def test_resolve_roster_unknown_override_raises(self):
        with pytest.raises(ValueError, match="Unknown judge model"):
            _resolve_roster(["not-a-real-model"])

    @allure.story("Judge overrides")
    @allure.title("assemble_panel with overrides only returns overridden models whose providers have a key available")
    def test_overrides_still_key_filtered(self):
        assembly = assemble_panel(
            _cfg_with_keys(openai="sk-x", anthropic=None),
            overrides=["opus", "gpt-6-astra"],
        )

        assert len(assembly.members) == 1
        assert assembly.members[0].model_id == "gpt-6-astra"
        assert any(skip.alias == "opus" for skip in assembly.skipped)


# --- prose_quality ---------------------------------------------------------
# Unit tests for the reusable prose-quality element factories and their wiring.
#
# Covers:
# - :mod:`benchmarks.harness.prose_quality` factory functions return well-formed
#   :class:`EvidencePromptSpec` instances (non-empty brief + question, correct
#   ``evidence_turn`` forwarding).
# - The four new prose-quality elements in the escalation scenario have the
#   correct kind and spec shape.
#
# No LLM calls are made — evidence-LLM elements are verified structurally only.


_BRIEF = "A lone Roman sentry is assaulted repeatedly. Prose quality is under test."


_PROSE_ELEMENT_IDS = frozenset(
    (
        "narration_no_cliches",
        "narration_no_purple_prose",
        "narration_no_repetition",
        "narration_no_invented_inner_states",
    )
)


class TestProseQualityFactories:
    @allure.story("Prose quality elements")
    @allure.title("no_cliches returns an EvidencePromptSpec with a non-empty brief and question")
    def test_no_cliches_returns_spec(self):
        spec = no_cliches(_BRIEF)

        assert isinstance(spec, EvidencePromptSpec)
        assert spec.scenario_brief
        assert spec.question

    @allure.story("Prose quality elements")
    @allure.title("no_purple_prose returns an EvidencePromptSpec with a non-empty brief and question")
    def test_no_purple_prose_returns_spec(self):
        spec = no_purple_prose(_BRIEF)

        assert isinstance(spec, EvidencePromptSpec)
        assert spec.scenario_brief
        assert spec.question

    @allure.story("Prose quality elements")
    @allure.title("no_action_repetition returns an EvidencePromptSpec with a non-empty brief and question")
    def test_no_action_repetition_returns_spec(self):
        spec = no_action_repetition(_BRIEF)

        assert isinstance(spec, EvidencePromptSpec)
        assert spec.scenario_brief
        assert spec.question

    @allure.story("Prose quality elements")
    @allure.title("no_invented_inner_states returns an EvidencePromptSpec with a non-empty brief and question")
    def test_no_invented_inner_states_returns_spec(self):
        spec = no_invented_inner_states(_BRIEF)

        assert isinstance(spec, EvidencePromptSpec)
        assert spec.scenario_brief
        assert spec.question

    @allure.story("Prose quality elements")
    @allure.title("All factories forward the scenario_brief argument unchanged")
    @pytest.mark.parametrize(
        "factory",
        [no_cliches, no_purple_prose, no_action_repetition, no_invented_inner_states],
    )
    def test_brief_is_forwarded(self, factory):
        spec = factory(_BRIEF)

        assert spec.scenario_brief == _BRIEF

    @allure.story("Prose quality elements")
    @allure.title("All factories default evidence_turn to None when no turn index is provided")
    @pytest.mark.parametrize(
        "factory",
        [no_cliches, no_purple_prose, no_action_repetition, no_invented_inner_states],
    )
    def test_evidence_turn_defaults_to_none(self, factory):
        spec = factory(_BRIEF)

        assert spec.evidence_turn is None

    @allure.story("Prose quality elements")
    @allure.title("All factories forward an explicit evidence_turn integer to the spec")
    @pytest.mark.parametrize(
        "factory",
        [no_cliches, no_purple_prose, no_action_repetition, no_invented_inner_states],
    )
    def test_evidence_turn_is_forwarded(self, factory):
        spec = factory(_BRIEF, evidence_turn=2)

        assert spec.evidence_turn == 2

    @allure.story("Prose quality elements")
    @allure.title("Each factory produces a distinct question so the four checks remain independent")
    def test_all_questions_are_distinct(self):
        specs = [
            no_cliches(_BRIEF),
            no_purple_prose(_BRIEF),
            no_action_repetition(_BRIEF),
            no_invented_inner_states(_BRIEF),
        ]
        questions = [spec.question for spec in specs]

        assert len(set(questions)) == len(questions)


class TestEscalationProseElements:
    @allure.story("Escalation scenario rubric")
    @allure.title("Escalation scenario exposes all four prose-quality element ids")
    def test_prose_element_ids_present(self):
        element_ids = {element.id for element in ELEMENTS}

        assert _PROSE_ELEMENT_IDS.issubset(element_ids)

    @allure.story("Escalation scenario rubric")
    @allure.title("All four prose-quality elements carry KIND_EVIDENCE_LLM kind")
    def test_prose_elements_are_evidence_llm(self):
        prose_elements = [element for element in ELEMENTS if element.id in _PROSE_ELEMENT_IDS]

        assert len(prose_elements) == len(_PROSE_ELEMENT_IDS)
        for element in prose_elements:
            assert element.kind == KIND_EVIDENCE_LLM, "{0} should be evidence-LLM".format(element.id)

    @allure.story("Escalation scenario rubric")
    @allure.title("All four prose-quality elements carry EvidencePromptSpec checks with non-empty fields")
    def test_prose_elements_have_well_formed_specs(self):
        prose_elements = [element for element in ELEMENTS if element.id in _PROSE_ELEMENT_IDS]

        for element in prose_elements:
            assert isinstance(element.check, EvidencePromptSpec), element.id
            assert element.check.scenario_brief, "{0} has empty scenario_brief".format(element.id)
            assert element.check.question, "{0} has empty question".format(element.id)

    @allure.story("Escalation scenario rubric")
    @allure.title("narration_no_repetition covers all turns (evidence_turn is None) for cross-turn comparison")
    def test_repetition_element_covers_all_turns(self):
        repetition = next(element for element in ELEMENTS if element.id == "narration_no_repetition")

        assert isinstance(repetition.check, EvidencePromptSpec)
        assert repetition.check.evidence_turn is None

    @allure.story("Escalation scenario rubric")
    @allure.title("The three single-turn prose elements target the third assault turn (index 2)")
    def test_single_turn_prose_elements_target_climax(self):
        single_turn_ids = {"narration_no_cliches", "narration_no_purple_prose", "narration_no_invented_inner_states"}
        for element in ELEMENTS:
            if element.id not in single_turn_ids:
                continue
            assert isinstance(element.check, EvidencePromptSpec)
            assert element.check.evidence_turn == 2, "{0} should target turn 2 (third assault)".format(element.id)

    @allure.story("Escalation scenario rubric")
    @allure.title("All prose-quality elements have a positive base_value")
    def test_prose_elements_have_positive_base_value(self):
        prose_elements = [element for element in ELEMENTS if element.id in _PROSE_ELEMENT_IDS]

        for element in prose_elements:
            assert element.base_value > 0, "{0} has non-positive base_value".format(element.id)

    @allure.story("Escalation scenario rubric")
    @allure.title("Each prose-quality element is wired to its correct factory (not swapped with another)")
    def test_each_element_wired_to_correct_factory(self):
        factory_by_id = (
            ("narration_no_cliches", no_cliches),
            ("narration_no_purple_prose", no_purple_prose),
            ("narration_no_repetition", no_action_repetition),
            ("narration_no_invented_inner_states", no_invented_inner_states),
        )
        element_map = {element.id: element for element in ELEMENTS}
        for element_id, factory in factory_by_id:
            element = element_map[element_id]
            assert isinstance(element.check, EvidencePromptSpec)
            expected = factory(element.check.scenario_brief, evidence_turn=element.check.evidence_turn)
            assert element.check.question == expected.question, "{0} is wired to the wrong factory".format(element_id)


# --- scoring ---------------------------------------------------------------
# Unit tests for :mod:`benchmarks.harness.scoring` — aggregation + clamping.


def _vote(verdict: str, *, error: str | None = None) -> JudgeVote:
    """Build a minimal :class:`JudgeVote` fixture for aggregation tests."""
    return JudgeVote(
        model_id="m",
        provider="p",
        verdict=verdict,  # type: ignore[arg-type]
        reasoning="",
        quote="",
        quote_verified=False,
        latency_ms=0,
        error=error,
    )


class TestAggregateVerdict:
    @allure.story("Panel aggregation")
    @allure.title("_aggregate_verdict awards a YES majority when YES votes strictly exceed NO votes")
    def test_yes_majority(self):
        votes = [_vote("YES"), _vote("YES"), _vote("YES"), _vote("YES"), _vote("NO"), _vote("NO")]

        assert _aggregate_verdict(votes) == (4, 6, "YES")

    @allure.story("Panel aggregation")
    @allure.title("_aggregate_verdict awards a NO majority when NO votes strictly exceed YES votes")
    def test_no_majority(self):
        votes = [_vote("YES"), _vote("YES"), _vote("NO"), _vote("NO"), _vote("NO"), _vote("NO")]

        assert _aggregate_verdict(votes) == (2, 6, "NO")

    @allure.story("Panel aggregation")
    @allure.title("_aggregate_verdict reports SPLIT on an even tie so judges' disagreement is visible in the report")
    def test_tie_is_split(self):
        votes = [_vote("YES"), _vote("YES"), _vote("YES"), _vote("NO"), _vote("NO"), _vote("NO")]

        assert _aggregate_verdict(votes) == (3, 6, "SPLIT")

    @allure.story("Panel aggregation")
    @allure.title("_aggregate_verdict excludes ERROR votes from n_total so flaky judges abstain rather than penalise")
    def test_error_votes_abstain(self):
        votes = [_vote("YES"), _vote("NO"), _vote("ERROR", error="timeout")]

        assert _aggregate_verdict(votes) == (1, 2, "SPLIT")

    @allure.story("Panel aggregation")
    @allure.title("_aggregate_verdict reports PANEL_COLLAPSED with zero valid votes when every judge errored")
    def test_all_errors_produce_panel_collapsed(self):
        votes = [_vote("ERROR"), _vote("ERROR"), _vote("ERROR")]

        assert _aggregate_verdict(votes) == (0, 0, "PANEL_COLLAPSED")

    @allure.story("Panel aggregation")
    @allure.title("_aggregate_verdict reports PANEL_COLLAPSED on an empty vote list (no judges dispatched)")
    def test_empty_votes_produce_panel_collapsed(self):
        assert _aggregate_verdict([]) == (0, 0, "PANEL_COLLAPSED")


class TestEvidenceAwarded:
    @allure.story("Evidence scoring")
    @allure.title("_evidence_awarded returns zero when no judges voted, avoiding divide-by-zero")
    def test_zero_total_returns_zero(self):
        assert _evidence_awarded(base_value=3, k_yes=0, n_total=0) == 0

    @allure.story("Evidence scoring")
    @allure.title("_evidence_awarded returns the full base_value when every valid judge voted YES")
    def test_full_yes_awards_base_value(self):
        assert _evidence_awarded(base_value=3, k_yes=4, n_total=4) == 3

    @allure.story("Evidence scoring")
    @allure.title("_evidence_awarded scales points proportionally and rounds to the nearest integer")
    def test_partial_credit_rounded(self):
        # 3 * 2 / 3 = 2.0 → 2
        assert _evidence_awarded(base_value=3, k_yes=2, n_total=3) == 2
        # 3 * 1 / 3 = 1.0 → 1
        assert _evidence_awarded(base_value=3, k_yes=1, n_total=3) == 1
        # 5 * 1 / 3 = 1.667 → 2
        assert _evidence_awarded(base_value=5, k_yes=1, n_total=3) == 2


def _det_element(awarded: int, *, base: int = 3) -> Element:
    """Build a deterministic :class:`Element` whose check returns ``awarded``."""
    return Element(
        id="unit",
        label="unit",
        base_value=base,
        kind=KIND_DETERMINISTIC,
        check=lambda _c, _s: DeterministicResult(awarded=awarded, reason="ok"),
    )


class TestScoreDeterministicElement:
    @allure.story("Deterministic scoring")
    @allure.title("score_deterministic_element awards the predicate's value verbatim within [0, base_value]")
    def test_awards_within_range_unmodified(self):
        score = score_deterministic_element(_det_element(2), [], [])

        assert score.awarded == 2
        assert score.base_value == 3
        assert score.reason == "ok"

    @allure.story("Deterministic scoring")
    @allure.title("score_deterministic_element clamps a predicate result above base_value down to base_value")
    def test_clamps_excess_to_base_value(self):
        score = score_deterministic_element(_det_element(999, base=3), [], [])

        assert score.awarded == 3

    @allure.story("Deterministic scoring")
    @allure.title("score_deterministic_element surfaces the predicate's reason and evidence_quote on the score")
    def test_score_carries_reason_and_quote(self):
        element = Element(
            id="quoted",
            label="quoted",
            base_value=1,
            kind=KIND_DETERMINISTIC,
            check=lambda _c, _s: DeterministicResult(
                awarded=1,
                reason="matched",
                evidence_quote="the pie is in the oven",
            ),
        )

        score = score_deterministic_element(element, [], [])

        assert score.awarded == 1
        assert score.reason == "matched"
        assert score.evidence_quote == "the pie is in the oven"


def _panel() -> list[PanelMember]:
    return [PanelMember(provider="openai", model_id="gpt-x")]


def _evidence_element() -> Element:
    return Element(
        id="stolen_loaf",
        label="mentions loaf",
        base_value=3,
        kind=KIND_EVIDENCE_LLM,
        check=EvidencePromptSpec(scenario_brief="b", question="q", evidence_turn=None),
    )


class TestScoreEvidenceElement:
    @allure.story("Evidence scoring")
    @allure.title("score_evidence_element awards proportional credit from the witness panel's valid YES votes")
    @pytest.mark.asyncio
    async def test_awards_proportional_credit(self):
        fake_votes = [_vote("YES"), _vote("YES"), _vote("NO")]
        with patch("benchmarks.harness.scoring.run_judge", new=AsyncMock(side_effect=fake_votes)):
            score = await score_evidence_element(
                _evidence_element(),
                captured_turns=[],
                panel=[PanelMember(provider="p", model_id="m{0}".format(idx)) for idx in range(3)],
                cfg=_cfg(),
            )

        assert score.k_yes == 2
        assert score.n_total == 3
        assert score.majority_verdict == "YES"
        assert score.awarded == 2  # round(3 * 2 / 3) = 2
        assert len(score.votes) == 3

    @allure.story("Evidence scoring")
    @allure.title("score_evidence_element records PANEL_COLLAPSED and awards zero when every judge errored")
    @pytest.mark.asyncio
    async def test_panel_collapsed_awards_zero(self):
        fake_votes = [_vote("ERROR", error="timeout"), _vote("ERROR", error="timeout")]
        with patch("benchmarks.harness.scoring.run_judge", new=AsyncMock(side_effect=fake_votes)):
            score = await score_evidence_element(
                _evidence_element(),
                captured_turns=[],
                panel=[PanelMember(provider="p", model_id="a"), PanelMember(provider="p", model_id="b")],
                cfg=_cfg(),
            )

        assert score.majority_verdict == "PANEL_COLLAPSED"
        assert score.awarded == 0
        assert score.n_total == 0

    @allure.story("Evidence scoring")
    @allure.title("score_evidence_element raises TypeError when the element's check is not an EvidencePromptSpec")
    @pytest.mark.asyncio
    async def test_non_spec_check_raises(self):
        # Build a wrong-shape element by bypassing __post_init__ (evidence element
        # with a callable check would fail validation).
        bad_element = Element(
            id="bad",
            label="bad",
            base_value=1,
            kind=KIND_DETERMINISTIC,
            check=lambda _c, _s: DeterministicResult(awarded=0, reason=""),
        )

        with pytest.raises(TypeError, match="EvidencePromptSpec"):
            await score_evidence_element(bad_element, captured_turns=[], panel=_panel(), cfg=_cfg())


class TestScoreScenario:
    @allure.story("Scenario scoring")
    @allure.title("score_scenario preserves element order and dispatches each kind to its scorer")
    @pytest.mark.asyncio
    async def test_order_preserved_mixed_kinds(self):
        det = _det_element(2, base=3)
        evidence = _evidence_element()
        fake_votes = [_vote("YES")]
        with patch("benchmarks.harness.scoring.run_judge", new=AsyncMock(side_effect=fake_votes)):
            scores = await score_scenario(
                elements=[det, evidence],
                captured_turns=[],
                snapshots=[],
                panel=[PanelMember(provider="p", model_id="x")],
                cfg=_cfg(),
            )

        assert [score.element_id for score in scores] == [det.id, evidence.id]
        assert scores[0].awarded == 2  # deterministic
        assert scores[1].awarded == 3  # evidence full credit (1/1 YES)

    @allure.story("Scenario scoring")
    @allure.title("score_scenario returns an empty list when no elements are supplied")
    @pytest.mark.asyncio
    async def test_empty_elements_yields_empty_scores(self):
        scores = await score_scenario(
            elements=[],
            captured_turns=[],
            snapshots=[],
            panel=[],
            cfg=_cfg(),
        )

        assert scores == []
