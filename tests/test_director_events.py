"""Unit tests for the clock tick of ``cast.director.decide`` and the memories of ``cast.director.events``."""

from __future__ import annotations

from unittest.mock import MagicMock

import allure
import pytest

from cast.director.decide import tick_time
from cast.director.events import build_memory_event
from cast.director.stage import Turn
from knowledge import salience as salience_presets
from knowledge.memory import MemoryEventResult, MemoryManager
from knowledge.node import KnowledgeScope
from models.game_state import GameState, PlayerState
from models.location import Location
from tests._cast_helpers import build_stage, make_turn
from tests._factories import make_game_state
from tests._uuid_helpers import make_uuid
from tests.director_helpers import route_plan
from timeline.event import GameEvent

pytestmark = [allure.epic("Game Timeline"), allure.feature("Director event resolution")]


def _make_state() -> GameState:
    tavern_id = make_uuid("tavern")
    gs = make_game_state(
        player=PlayerState(location_id=tavern_id),
    )
    gs.locations[tavern_id] = Location(
        name="Tavern",
        npcs_present=[make_uuid("npc-1"), make_uuid("npc-2")],
    )
    return gs


def _tick(gs: GameState, *events: GameEvent, time_cost_override: float | None = None) -> tuple[Turn, MagicMock]:
    """Schedule *events*, tick one EXPLORE turn, and return the turn and the memory manager."""
    memory_mgr = MagicMock(spec=MemoryManager)
    memory_mgr.create_memory_from_event.return_value = MemoryEventResult(canonical_id=None, all_ids=())
    stage = build_stage(gs, memory_manager=memory_mgr)
    for event in events:
        stage.event_manager.schedule(event)
    turn = make_turn(
        stage, route_plan("EXPLORE").model_copy(update={"time_cost_override": time_cost_override}), "look around"
    )
    tick_time(stage, turn)
    return turn, memory_mgr


@allure.story("Time advance")
class TestTickTime:
    @allure.title("tick_time() advances the clock by the action's time cost")
    def test_default_time_cost(self):
        gs = _make_state()

        turn, _ = _tick(gs)

        assert turn.completed_events == []
        assert gs.game_clock > 0

    @allure.title("tick_time() honors an explicit time override when provided")
    def test_time_override(self):
        gs = _make_state()

        _tick(gs, time_cost_override=4.5)

        assert gs.game_clock == pytest.approx(4.5)

    @allure.title("Local events reach the Narrator; remote and placeless ones become memories")
    def test_local_events_are_narrated_and_remote_ones_remembered(self):
        gs = _make_state()
        turn, memory_mgr = _tick(
            gs,
            GameEvent(name="Brawl", scheduled_at=0, duration=1, location_id=make_uuid("tavern")),
            GameEvent(name="Fire", scheduled_at=0, duration=1, location_id=make_uuid("market"), scope="world"),
            GameEvent(name="Omen", scheduled_at=0, duration=1, location_id=None),
            time_cost_override=2.0,
        )

        assert turn.raw_outputs.completed_events == ["Brawl"]
        remembered = [call.args[0] for call in memory_mgr.create_memory_from_event.call_args_list]
        assert {event.event_description for event in remembered} == {"Fire", "Omen"}
        fire = next(event for event in remembered if event.event_description == "Fire")
        assert fire.scope == KnowledgeScope.WORLD
        assert fire.location_id == make_uuid("market")
        assert fire.witness_ids == []  # "market" is not a known location
        assert fire.slots.action == "Fire"
        assert fire.salience == pytest.approx(salience_presets.REMOTE_EVENT)


@allure.story("Memory event")
class TestBuildMemoryEvent:
    @allure.title("build_memory_event() uses on_complete_description as the event summary when present")
    def test_uses_on_complete_description(self):
        gs = _make_state()
        ev = GameEvent(
            name="Riot",
            scheduled_at=0,
            duration=1,
            scope="city",
            location_id=make_uuid("tavern"),
            on_complete_description="A riot breaks out.",
        )

        memory_event = build_memory_event(ev, gs)

        assert memory_event.event_description == "A riot breaks out."
        assert memory_event.scope == KnowledgeScope.CITY
        assert memory_event.location_id == make_uuid("tavern")
        assert memory_event.witness_ids == [make_uuid("npc-1"), make_uuid("npc-2")]
        assert memory_event.salience == pytest.approx(salience_presets.REMOTE_EVENT)
        assert memory_event.slots.action == "Riot"
        assert memory_event.slots.outcome == "A riot breaks out."

    @allure.title("build_memory_event() falls back to the event name when no description is set")
    def test_falls_back_to_name(self):
        gs = _make_state()
        ev = GameEvent(name="Parade", scheduled_at=0, duration=1, location_id=make_uuid("tavern"))

        memory_event = build_memory_event(ev, gs)

        assert memory_event.event_description == "Parade"
        assert memory_event.slots.action == "Parade"
        assert memory_event.slots.outcome is None

    @allure.title("build_memory_event() returns no witnesses when the location is unknown")
    def test_no_witnesses_when_location_unknown(self):
        gs = _make_state()
        ev = GameEvent(name="Comet", scheduled_at=0, duration=1, location_id=make_uuid("unknown"))

        memory_event = build_memory_event(ev, gs)

        assert memory_event.witness_ids == []


@allure.story("Scope mapping")
class TestScopeMapping:
    @allure.title("A memory event keeps the event's scope label as a KnowledgeScope value")
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("local", KnowledgeScope.LOCAL),
            ("city", KnowledgeScope.CITY),
            ("region", KnowledgeScope.REGION),
            ("country", KnowledgeScope.COUNTRY),
            ("world", KnowledgeScope.WORLD),
        ],
    )
    def test_known_scopes(self, raw, expected):
        event = GameEvent(name="Riot", scheduled_at=0, duration=1, scope=raw)
        assert build_memory_event(event, _make_state()).scope == expected

    @allure.title("An unknown scope label is remembered as LOCAL")
    def test_unknown_scope_defaults_to_local(self):
        event = GameEvent(name="Riot", scheduled_at=0, duration=1, scope="galactic")
        assert build_memory_event(event, _make_state()).scope == KnowledgeScope.LOCAL
