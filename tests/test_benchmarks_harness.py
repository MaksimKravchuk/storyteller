"""Benchmark harness types, narrator transcript capture and dice seeding."""

from __future__ import annotations

import allure
import pytest

from benchmarks.harness.runner import _dice_seed
from benchmarks.harness.transcript import NarratorCapture
from benchmarks.harness.types import (
    KIND_DETERMINISTIC,
    KIND_EVIDENCE_LLM,
    DeterministicResult,
    Element,
    EvidencePromptSpec,
    Scenario,
    ScriptTurn,
)
from cast.schemas.turn_outputs import DialogueEntry, TurnOutputs

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


# --- types -----------------------------------------------------------------
# Validation tests for frozen benchmark types — invariant enforcement.


def _good_script() -> tuple[ScriptTurn, ...]:
    return (ScriptTurn(player_action="look"),)


def _good_elements() -> tuple[Element, ...]:
    return (
        Element(
            id="e1",
            label="e1",
            base_value=1,
            kind=KIND_DETERMINISTIC,
            check=lambda _c, _s: DeterministicResult(awarded=0, reason=""),
        ),
    )


class TestDeterministicResult:
    @allure.story("Type invariants")
    @allure.title("DeterministicResult rejects negative awarded values at construction")
    def test_negative_awarded_raises(self):
        with pytest.raises(ValueError, match="non-negative"):
            DeterministicResult(awarded=-1, reason="bad")

    @allure.story("Type invariants")
    @allure.title("DeterministicResult accepts zero and positive awarded values")
    def test_zero_and_positive_allowed(self):
        DeterministicResult(awarded=0, reason="none")
        DeterministicResult(awarded=3, reason="full")


class TestElementValidation:
    @allure.story("Type invariants")
    @allure.title("Element rejects a non-positive base_value at construction")
    def test_zero_base_value_raises(self):
        with pytest.raises(ValueError, match="base_value must be positive"):
            Element(
                id="e",
                label="e",
                base_value=0,
                kind=KIND_DETERMINISTIC,
                check=lambda _c, _s: DeterministicResult(awarded=0, reason=""),
            )

    @allure.story("Type invariants")
    @allure.title("Element rejects a deterministic kind paired with an EvidencePromptSpec check")
    def test_deterministic_kind_with_spec_check_raises(self):
        with pytest.raises(TypeError, match="callable check"):
            Element(
                id="e",
                label="e",
                base_value=1,
                kind=KIND_DETERMINISTIC,
                check=EvidencePromptSpec(scenario_brief="", question=""),
            )

    @allure.story("Type invariants")
    @allure.title("Element rejects an evidence_llm kind paired with a callable check")
    def test_evidence_kind_with_callable_check_raises(self):
        with pytest.raises(TypeError, match="EvidencePromptSpec"):
            Element(
                id="e",
                label="e",
                base_value=1,
                kind=KIND_EVIDENCE_LLM,
                check=lambda _c, _s: DeterministicResult(awarded=0, reason=""),
            )


class TestScenarioValidation:
    @allure.story("Type invariants")
    @allure.title("Scenario rejects an empty script at construction")
    def test_empty_script_raises(self):
        with pytest.raises(ValueError, match="at least one script turn"):
            Scenario(
                id="s",
                label="s",
                build_state=lambda: None,  # type: ignore[arg-type,return-value]
                script=(),
                elements=_good_elements(),
            )

    @allure.story("Type invariants")
    @allure.title("Scenario rejects an empty elements tuple at construction")
    def test_empty_elements_raises(self):
        with pytest.raises(ValueError, match="at least one element"):
            Scenario(
                id="s",
                label="s",
                build_state=lambda: None,  # type: ignore[arg-type,return-value]
                script=_good_script(),
                elements=(),
            )

    @allure.story("Type invariants")
    @allure.title("Scenario rejects duplicate element ids that would corrupt report aggregation")
    def test_duplicate_element_ids_raise(self):
        duplicate = Element(
            id="dup",
            label="dup",
            base_value=1,
            kind=KIND_DETERMINISTIC,
            check=lambda _c, _s: DeterministicResult(awarded=0, reason=""),
        )
        with pytest.raises(ValueError, match="duplicate element ids"):
            Scenario(
                id="s",
                label="s",
                build_state=lambda: None,  # type: ignore[arg-type,return-value]
                script=_good_script(),
                elements=(duplicate, duplicate),
            )


# --- transcript ------------------------------------------------------------
# Unit tests for :mod:`benchmarks.harness.transcript` — narrator capture.


class _StubNarrator:
    """Minimal stand-in for the engine's Narrator — records execute calls."""

    def __init__(self) -> None:
        self.calls: list = []

    async def execute(self, input_data, context=None):
        self.calls.append(input_data)
        return "narration-{0}".format(len(self.calls))


class _StubDirector:
    def __init__(self, narrator: _StubNarrator) -> None:
        self._narrator = narrator


class _StubEngine:
    """Stand-in for ``GameEngine`` exposing the private ``_director`` attribute."""

    def __init__(self, director) -> None:
        self._director = director


def _outputs() -> TurnOutputs:
    return TurnOutputs(dialogue=[DialogueEntry(npc_name="Marcus", response="Hi")])


class TestNarratorCaptureAttach:
    @allure.story("Narrator capture")
    @allure.title("attach raises RuntimeError when the engine has no restored director to wrap")
    def test_attach_without_director_raises(self):
        engine = _StubEngine(director=None)
        capture = NarratorCapture()

        with pytest.raises(RuntimeError, match="running engine"):
            capture.attach(engine)

    @allure.story("Narrator capture")
    @allure.title("attach swaps the narrator's execute with a wrapper that records TurnOutputs payloads")
    @pytest.mark.asyncio
    async def test_attach_wraps_execute_and_records_payloads(self):
        narrator = _StubNarrator()
        engine = _StubEngine(_StubDirector(narrator))
        capture = NarratorCapture()
        capture.attach(engine)

        payload = _outputs()
        result = await narrator.execute(payload)

        assert result == "narration-1"
        assert capture.outputs == [payload]

    @allure.story("Narrator capture")
    @allure.title("attach ignores non-TurnOutputs inputs but still forwards them to the real narrator")
    @pytest.mark.asyncio
    async def test_non_turn_outputs_input_forwarded_but_not_buffered(self):
        narrator = _StubNarrator()
        engine = _StubEngine(_StubDirector(narrator))
        capture = NarratorCapture()
        capture.attach(engine)

        result = await narrator.execute("a string that is not TurnOutputs")

        assert result == "narration-1"
        assert capture.outputs == []


class TestNarratorCapturePopNext:
    @allure.story("Narrator capture")
    @allure.title("pop_next returns buffered payloads in FIFO order")
    @pytest.mark.asyncio
    async def test_pop_next_fifo(self):
        narrator = _StubNarrator()
        engine = _StubEngine(_StubDirector(narrator))
        capture = NarratorCapture()
        capture.attach(engine)
        first_payload = _outputs()
        second_payload = _outputs()
        await narrator.execute(first_payload)
        await narrator.execute(second_payload)

        assert capture.pop_next() is first_payload
        assert capture.pop_next() is second_payload

    @allure.story("Narrator capture")
    @allure.title("pop_next raises IndexError when the buffer is empty so short-circuit turns fail loudly")
    def test_pop_next_empty_raises(self):
        capture = NarratorCapture()

        with pytest.raises(IndexError, match="empty"):
            capture.pop_next()


# --- runner_seed -----------------------------------------------------------
# Tests for the harness dice-seed derivation.


class TestDiceSeed:
    """``_dice_seed`` is stable per (scenario, iteration) and varies across both."""

    @allure.story("Stability")
    @allure.title("Same scenario + iteration always yields the same seed")
    def test_seed_is_stable(self) -> None:
        assert _dice_seed("npc_autonomy_murder_plot", 0) == _dice_seed("npc_autonomy_murder_plot", 0)

    @allure.story("Variation")
    @allure.title("Iteration index changes the seed so dice vary across iterations")
    def test_seed_varies_by_iteration(self) -> None:
        assert _dice_seed("npc_autonomy_murder_plot", 0) != _dice_seed("npc_autonomy_murder_plot", 1)

    @allure.story("Variation")
    @allure.title("Scenario id changes the seed so scenarios roll independently")
    def test_seed_varies_by_scenario(self) -> None:
        assert _dice_seed("scenario_a", 3) != _dice_seed("scenario_b", 3)
