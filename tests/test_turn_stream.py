"""Tests for the live turn stream: event channel, sentence moderation gate, engine wiring."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field
from unittest.mock import AsyncMock, MagicMock

import allure
import pytest

from engine import game_engine, moderation
from llm import turn_stream
from safety import moderator as moderator_mod
from safety import result as result_mod
from tests import _cast_helpers, _factories, _turn_stream_helpers, director_helpers

GameEngine = game_engine.GameEngine
SentenceGate = moderation.SentenceGate
moderate_narration = moderation.moderate_narration
Moderator = moderator_mod.Moderator
ModerationCategory = result_mod.ModerationCategory
ModerationSeverity = result_mod.ModerationSeverity
HeldProvider = _turn_stream_helpers.HeldProvider
RecordingSink = _turn_stream_helpers.RecordingSink
bounded = _turn_stream_helpers.bounded
settle = _turn_stream_helpers.settle

pytestmark = [
    allure.epic("Narrative Delivery"),
    allure.feature("Live turn stream"),
    pytest.mark.asyncio,
]


@dataclass
class _FlagSubstringProvider:
    """Moderation provider flagging any text containing ``needle``; records what it saw."""

    needle: str = "\0"
    name: str = "flag-substring"
    seen: list[str] = field(default_factory=list)

    async def score(self, text: str) -> Mapping[ModerationCategory, ModerationSeverity]:
        self.seen.append(text)
        return {ModerationCategory.HATE: ModerationSeverity.HIGH} if self.needle in text else {}


async def _emit(text: str) -> None:
    handler = turn_stream.delta_handler()
    assert handler is not None
    await handler(text)


async def _narrate_with_hit() -> str:
    await _emit("Fine. ")
    await _emit("A slur. ")
    return "Fine. A slur."


async def _narrate_then_fail() -> str:
    await _emit("Half a passage. ")
    raise RuntimeError("narrator down")


async def _director_execute(_: str, context: dict | None = None) -> str:
    await turn_stream.emit_stage("acting")
    await _emit("Rain falls.")
    return "Rain falls."


@allure.story("Event channel")
@allure.title("Stage and delta emits are no-ops when no sink is bound")
async def test_emits_without_sink_are_noops() -> None:
    await turn_stream.emit_stage("acting")
    assert turn_stream.delta_handler() is None
    assert turn_stream.current_sink() is None


@allure.story("Event channel")
@allure.title("A bound sink receives stages; muted(True) hides it and muted(False) keeps it")
async def test_bound_and_muted_sink() -> None:
    sink = RecordingSink()
    with turn_stream.bound(sink):
        await turn_stream.emit_stage("acting")
        with turn_stream.muted(True):
            await turn_stream.emit_stage("hidden")
        with turn_stream.muted(False):
            await turn_stream.emit_stage("narrating")
    await turn_stream.emit_stage("after")
    assert sink.stages == ["acting", "narrating"]


@allure.story("Sentence gate")
@allure.title("Without a moderator the gate forwards deltas unchanged and immediately")
async def test_gate_passthrough_without_moderator() -> None:
    sink = RecordingSink()
    gate = SentenceGate(None, sink)
    await gate.delta("Hel")
    await gate.delta("lo")
    await gate.flush()
    assert sink.deltas == ["Hel", "lo"]


@allure.story("Sentence gate")
@allure.title("With a moderator the gate releases only checked, completed sentences, then the tail on flush")
async def test_gate_releases_checked_sentences() -> None:
    provider = _FlagSubstringProvider()
    sink = RecordingSink()
    gate = SentenceGate(Moderator(providers=[provider]), sink)
    await gate.delta("The door creaks. A gu")
    await gate.delta("ard «waits.» Then")
    await gate.flush()
    assert sink.deltas == ["The door creaks. ", "A guard «waits.» ", "Then"]
    assert provider.seen == sink.deltas


@allure.story("Sentence gate")
@allure.title("Sentence checks run while the Narrator keeps streaming; release still waits for each check, in order")
async def test_gate_pipelines_checks() -> None:
    provider = HeldProvider()
    sink = RecordingSink()
    gate = SentenceGate(Moderator(providers=[provider]), sink)
    await bounded(gate.delta("One. "))
    await bounded(gate.delta("Two. "))
    await settle()
    assert provider.seen == ["One. ", "Two. "]
    assert sink.deltas == []
    provider.release.set()
    await gate.flush()
    assert sink.deltas == ["One. ", "Two. "]


@allure.story("Sentence gate")
@allure.title("A flagged sentence is never released and stops everything after it")
async def test_gate_blocks_after_flagged_sentence() -> None:
    sink = RecordingSink()
    gate = SentenceGate(Moderator(providers=[_FlagSubstringProvider(needle="slur")]), sink)
    await gate.delta("Calm start. A slur here. ")
    await gate.delta("More text. ")
    await gate.flush()
    assert sink.deltas == []
    assert gate.blocked is not None


@allure.story("Engine wiring")
@allure.title("moderate_narration drops queued sentences when the Narrator fails mid-stream")
async def test_moderate_narration_cancels_gate_on_failure() -> None:
    sink = RecordingSink()
    with turn_stream.bound(sink), pytest.raises(RuntimeError):
        await moderate_narration(Moderator(providers=[_FlagSubstringProvider()]), _narrate_then_fail)
    await settle()
    assert sink.deltas == []


@allure.story("Engine wiring")
@allure.title("moderate_narration replaces the whole passage when a streamed sentence is flagged")
async def test_moderate_narration_falls_back_on_streamed_hit() -> None:
    moderator = Moderator(providers=[_FlagSubstringProvider(needle="slur")])
    sink = RecordingSink()

    with turn_stream.bound(sink):
        narration = await moderate_narration(moderator, _narrate_with_hit)

    assert sink.deltas == ["Fine. "]
    assert "slur" not in narration


@allure.story("Engine wiring")
@allure.title("process_action inside a bound stream forwards stage events through the moderation gate")
async def test_process_action_streams_through_gate() -> None:
    engine = GameEngine(moderator=None)
    director = MagicMock()
    director.execute = AsyncMock(side_effect=_director_execute)
    engine._director = director
    sink = RecordingSink()

    with turn_stream.bound(sink):
        narration = await engine.process_action("wait")

    assert narration == "Rain falls."
    assert sink.stages == ["acting"]
    assert sink.deltas == ["Rain falls."]


class _HeldReflect:
    """Async stub for the Chronicler that signals entry and waits until released."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def run(self, *args, **kwargs) -> MagicMock:
        self.entered.set()
        await self.release.wait()
        return MagicMock(new_threads=(), updated_threads=(), life_goals=(), world_mood=None, offscreen_events=())


async def _stream_two_sentences(*args, **kwargs) -> str:
    await _emit("First sentence. Final sentence.")
    return "First sentence. Final sentence."


async def _run_moderated_move(sink: RecordingSink, stage) -> str:
    moderator = Moderator(providers=[_FlagSubstringProvider()])
    with turn_stream.bound(sink):
        return await moderate_narration(
            moderator,
            lambda: _cast_helpers.run_turn(stage, director_helpers.route_plan("MOVE"), "I walk out."),
        )


def _reflect_flush_stage(held: _HeldReflect):
    gs = _factories.make_game_state()
    chronicler = director_helpers.make_mock_agent()
    chronicler.execute = AsyncMock(side_effect=held.run)
    stage = _cast_helpers.build_stage(gs, world_chronicler=chronicler)
    stage.cast.narrator.execute = AsyncMock(side_effect=_stream_two_sentences)
    return stage


async def _wait_and_snapshot(held: _HeldReflect, sink: RecordingSink) -> str:
    await bounded(held.entered.wait())
    await settle()
    return "".join(sink.deltas)


@allure.story("Engine wiring")
@allure.title("With sentence moderation on, the final sentence flushes to SSE before Reflect finishes")
async def test_final_sentence_flushes_before_reflect_completes() -> None:
    held = _HeldReflect()
    stage = _reflect_flush_stage(held)
    sink = RecordingSink()
    task = asyncio.create_task(_run_moderated_move(sink, stage))
    try:
        delivered = await _wait_and_snapshot(held, sink)
    finally:
        held.release.set()
        await bounded(task)
    assert delivered == "First sentence. Final sentence."
