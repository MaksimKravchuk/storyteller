"""Tests for cast/_reliability_metrics contextvar counters."""

from __future__ import annotations

from unittest.mock import AsyncMock

import allure
import pytest

from cast import _reliability_metrics as reliability_metrics
from cast.narrator import Narrator
from cast.schemas.turn_outputs import TurnOutputs
from knowledge.graph import KnowledgeGraph
from llm import call_logger as call_logger_mod, turn_event_logger as turn_event_logger_mod
from models import game_state as game_state_mod, scene as scene_mod, setting as setting_mod
from tests._uuid_helpers import make_uuid

agent_stack = call_logger_mod.agent_stack
current_session_id = call_logger_mod.current_session_id
get_and_clear_events = turn_event_logger_mod.get_and_clear_events
record_turn_event = turn_event_logger_mod.record_turn_event
reset_events = turn_event_logger_mod.reset_events
turn_event_buffer = turn_event_logger_mod.turn_event_buffer
turn_event_sequence_counter = turn_event_logger_mod.turn_event_sequence_counter
GameState = game_state_mod.GameState
PointOfInterest = scene_mod.PointOfInterest
Scene = scene_mod.Scene
SceneNPC = scene_mod.SceneNPC
Setting = setting_mod.Setting


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Reliability metering")
@allure.story("Counter reset")
@allure.title("reset_counters initialises an empty counter map")
def test_reset_initialises_empty_map():
    reliability_metrics.reliability_counters.set(None)

    reliability_metrics.reset_counters()

    assert reliability_metrics.snapshot_counters() == {}


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Reliability metering")
@allure.story("Counter reset")
@allure.title("reset_counters clears prior counts")
def test_reset_clears_prior_counts():
    reliability_metrics.reset_counters()
    reliability_metrics.record_fallback("narrator", "visible_entities")

    reliability_metrics.reset_counters()

    assert reliability_metrics.snapshot_counters() == {}


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Reliability metering")
@allure.story("Record fallback")
@allure.title("record_fallback is a no-op when counters were never reset")
def test_record_fallback_noop_without_reset():
    reliability_metrics.reliability_counters.set(None)

    reliability_metrics.record_fallback("dramaturge", "consistency_pass")

    assert reliability_metrics.snapshot_counters() == {}


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Reliability metering")
@allure.story("Record fallback")
@allure.title("record_fallback increments the matching agent+event_type cell")
def test_record_fallback_increments_cell():
    reliability_metrics.reset_counters()

    reliability_metrics.record_fallback("dramaturge", "consistency_pass")
    reliability_metrics.record_fallback("dramaturge", "scene_dispatch")
    reliability_metrics.record_fallback("dramaturge", "any_reason_again")

    snapshot = reliability_metrics.snapshot_counters()
    assert snapshot == {("dramaturge", "silent_fallback"): 3}


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Reliability metering")
@allure.story("Record retry")
@allure.title("record_retry increments the validation_retry cell once per call")
def test_record_retry_increments_per_attempt():
    reliability_metrics.reset_counters()

    reliability_metrics.record_retry("Director", attempt=1)
    reliability_metrics.record_retry("Director", attempt=2)

    snapshot = reliability_metrics.snapshot_counters()
    assert snapshot == {("Director", "validation_retry"): 2}


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Reliability metering")
@allure.story("Snapshot")
@allure.title("snapshot_counters returns a copy independent of further mutations")
def test_snapshot_is_independent_copy():
    reliability_metrics.reset_counters()
    reliability_metrics.record_fallback("narrator", "visible_entities")

    snapshot = reliability_metrics.snapshot_counters()
    reliability_metrics.record_fallback("narrator", "another")

    assert snapshot == {("narrator", "silent_fallback"): 1}
    assert reliability_metrics.snapshot_counters() == {("narrator", "silent_fallback"): 2}


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Reliability metering")
@allure.story("Snapshot")
@allure.title("snapshot_counters returns {} when counters were never initialised")
def test_snapshot_returns_empty_when_uninitialised():
    reliability_metrics.reliability_counters.set(None)

    assert reliability_metrics.snapshot_counters() == {}


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Reliability metering")
@allure.story("Multi-agent")
@allure.title("counters segregate by agent name")
def test_counters_segregate_by_agent():
    reliability_metrics.reset_counters()

    reliability_metrics.record_fallback("dramaturge", "consistency_pass")
    reliability_metrics.record_fallback("narrator", "visible_entities")
    reliability_metrics.record_retry("Director", attempt=1)

    snapshot = reliability_metrics.snapshot_counters()
    assert snapshot == {
        ("dramaturge", "silent_fallback"): 1,
        ("narrator", "silent_fallback"): 1,
        ("Director", "validation_retry"): 1,
    }


_NARRATION_BODY = "Narrated prose for the metering inertia test."


_PLAYER_ACTION_KEY = "player_action"


_GAME_STATE_KEY = "game_state"


def _make_game_state() -> GameState:
    setting = Setting(
        name="Ancient Rome",
        time_period="1st century AD",
        region="Italy",
        summary="The Roman Empire.",
    )
    kg = KnowledgeGraph()
    gs = GameState(setting=setting, knowledge_graph=kg)
    gs.current_scene = Scene(
        location_id=make_uuid("forum"),
        description="The bustling Roman Forum.",
        npcs_present=[SceneNPC(role="guard", uuid=make_uuid("npc-1"))],
        points_of_interest=[PointOfInterest(names=["fountain"])],
        ambient_description="The air smells of roasted nuts.",
    )
    return gs


def _make_narrator() -> Narrator:
    llm_client = AsyncMock()
    llm_client.send_message = AsyncMock(
        return_value=AsyncMock(
            body=_NARRATION_BODY,
            model="test-model",
            usage={"prompt_tokens": 10, "completion_tokens": 5},
        ),
    )
    return Narrator(llm_client=llm_client, language="English")


async def _run_once() -> str:
    """Drive one Narrator turn with the standard scene fixture."""
    narrator = _make_narrator()
    gs = _make_game_state()
    return await narrator.act(
        input_data=TurnOutputs(scene=gs.current_scene),
        context={_PLAYER_ACTION_KEY: "look around the forum", _GAME_STATE_KEY: gs},
    )


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Reliability metering")
@allure.story("Metering inertia")
@allure.title("Narrator output is byte-identical with metering buffer initialised vs torn down")
@pytest.mark.asyncio
async def test_narration_byte_identical_with_and_without_metering() -> None:
    reliability_metrics.reliability_counters.set(None)
    without_metering = await _run_once()

    reliability_metrics.reset_counters()
    with_metering = await _run_once()

    assert without_metering == with_metering == _NARRATION_BODY


def _raise_collect_failure(*_args, **_kwargs) -> None:
    """Module-level helper so monkeypatch can substitute Narrator's collect_for_turn."""
    raise RuntimeError("forced visible_entities failure")


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Reliability metering")
@allure.story("Metering inertia")
@allure.title("Narrator output is byte-identical when a fallback site fires under metering")
@pytest.mark.asyncio
async def test_narration_byte_identical_when_fallback_fires(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forces ``cast.visible_entities.collect_for_turn`` to raise so the Narrator's
    ``record_fallback("narrator", "visible_entities")`` site actually trips inside
    one of the two runs. Output must still match the un-metered baseline; if it
    diverges, metering has gained an unintended control-flow effect.
    """
    monkeypatch.setattr("cast.narrator.visible_entities.collect_for_turn", _raise_collect_failure)

    reliability_metrics.reliability_counters.set(None)
    without_metering = await _run_once()

    reliability_metrics.reset_counters()
    with_metering = await _run_once()

    assert without_metering == with_metering == _NARRATION_BODY
    # The second run had counters initialised, so the recorder should have fired.
    assert reliability_metrics.snapshot_counters() == {("narrator", "silent_fallback"): 1}


_SESSION_ID = "sess-abc"


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Turn event logger")
@allure.story("Buffer reset")
@allure.title("reset_events clears the turn_event_buffer back to an empty list")
def test_reset_clears_buffer():
    turn_event_buffer.set([{"event_type": "dice_contest"}])

    reset_events()

    assert turn_event_buffer.get(None) == []


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Turn event logger")
@allure.story("Buffer reset")
@allure.title("reset_events resets the sequence counter back to zero")
def test_reset_clears_sequence_counter():
    turn_event_sequence_counter.set([7])

    reset_events()

    assert turn_event_sequence_counter.get([0])[0] == 0


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Turn event logger")
@allure.story("Record event")
@allure.title("record_turn_event is a no-op when current_session_id is unset")
def test_record_noop_without_session_id():
    current_session_id.set(None)
    reset_events()

    record_turn_event("dice_contest", {"outcome": "actor_succeeds"})

    assert turn_event_buffer.get(None) == []


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Turn event logger")
@allure.story("Record event")
@allure.title("record_turn_event appends payload, auto-incrementing sequence")
def test_record_appends_entries_with_sequence():
    current_session_id.set(_SESSION_ID)
    reset_events()

    record_turn_event("dice_contest", {"outcome": "actor_succeeds"}, npc_id="npc-1")
    record_turn_event("item_list", {"expanded": ["dagger"]})

    snapshot = get_and_clear_events()
    assert len(snapshot) == 2
    assert snapshot[0]["event_type"] == "dice_contest"
    assert snapshot[0]["npc_id"] == "npc-1"
    assert snapshot[0]["sequence"] == 0
    assert snapshot[1]["event_type"] == "item_list"
    assert snapshot[1]["sequence"] == 1


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Turn event logger")
@allure.story("Record event")
@allure.title("record_turn_event picks up agent_name from the agent_stack top")
def test_record_inherits_agent_from_stack():
    current_session_id.set(_SESSION_ID)
    reset_events()
    agent_stack.set(["Director"])

    record_turn_event("dice_contest", {"outcome": "actor_succeeds"})

    events = get_and_clear_events()
    assert events[0]["agent_name"] == "Director"


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Turn event logger")
@allure.story("Buffer flush")
@allure.title("get_and_clear_events returns entries and empties the buffer")
def test_flush_empties_buffer():
    current_session_id.set(_SESSION_ID)
    reset_events()
    record_turn_event("dice_contest", {"outcome": "actor_succeeds"})

    first = get_and_clear_events()
    second = get_and_clear_events()

    assert len(first) == 1
    assert second == []


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Turn event logger")
@allure.story("Buffer flush")
@allure.title("get_and_clear_events returns [] when buffer was never initialised")
def test_flush_empty_when_never_initialised():
    turn_event_buffer.set(None)

    assert get_and_clear_events() == []
