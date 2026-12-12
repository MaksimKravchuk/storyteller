"""Tests for knowledge.scene_state — scene-delta read/write helpers (KER-13).

These exercise the graph-side persistence layer used by the INTERACT-
with-object path. ``record_scene_delta`` writes LOCAL/FACT/SESSION
nodes tagged ``scene_state`` + ``location_id``; the query helpers
read them back filtered by location or grouped by location.
"""

from __future__ import annotations

import allure
import pytest

from db.converters.scene import scene_to_row
from knowledge import (
    graph as graph_mod,
    node as node_mod,
    scene_consolidation as scene_consolidation_mod,
    scene_state as scene_state_mod,
)
from models import game_state as game_state_mod, scene as scene_mod, scene_action_log as scene_action_log_mod
from tests import _uuid_helpers as _uuid_helpers_mod, director_helpers as director_helpers_mod

KnowledgeGraph = graph_mod.KnowledgeGraph
CanonSource = node_mod.CanonSource
KnowledgeNode = node_mod.KnowledgeNode
KnowledgeScope = node_mod.KnowledgeScope
KnowledgeSource = node_mod.KnowledgeSource
_first_appearance_index = scene_consolidation_mod._first_appearance_index
_presence_start_index = scene_consolidation_mod._presence_start_index
SCENE_STATE_TAG = scene_state_mod.SCENE_STATE_TAG
all_scene_deltas = scene_state_mod.all_scene_deltas
record_scene_delta = scene_state_mod.record_scene_delta
INITIAL_GAME_CLOCK = game_state_mod.INITIAL_GAME_CLOCK
Scene = scene_mod.Scene
SceneNPC = scene_mod.SceneNPC
ActorKind = scene_action_log_mod.ActorKind
SceneActionEntry = scene_action_log_mod.SceneActionEntry
make_uuid = _uuid_helpers_mod.make_uuid
make_director = director_helpers_mod.make_director
make_game_state = director_helpers_mod.make_game_state

_TAVERN = make_uuid("tavern")
_FORUM = make_uuid("forum")


@allure.epic("Scene & Exploration")
@allure.feature("Scene state persistence")
class TestRecordSceneDelta:
    @allure.story("Node attributes")
    @allure.title("record_scene_delta writes a LOCAL/FACT/SESSION node carrying the location_id and scene_state tag")
    def test_record_delta_node_attributes(self):
        graph = KnowledgeGraph()
        node_id = record_scene_delta(
            graph,
            location_id=_TAVERN,
            delta_text="The front window is broken.",
            game_time=12.5,
        )
        node = graph.get_node(node_id)
        assert isinstance(node, KnowledgeNode)
        assert node.text == "The front window is broken."
        assert node.scope == KnowledgeScope.LOCAL
        assert node.source == KnowledgeSource.FACT
        assert node.canon == CanonSource.SESSION
        assert node.location_id == _TAVERN
        assert node.timestamp == pytest.approx(12.5)
        assert SCENE_STATE_TAG in node.tags
        assert str(_TAVERN) in node.tags

    @allure.story("Node attributes")
    @allure.title("record_scene_delta accepts the default game_time when no timestamp is provided")
    def test_record_delta_default_timestamp(self):
        graph = KnowledgeGraph()
        node_id = record_scene_delta(
            graph,
            location_id=_FORUM,
            delta_text="The statue of Jupiter is toppled.",
        )
        node = graph.get_node(node_id)
        assert node is not None
        assert node.timestamp == pytest.approx(INITIAL_GAME_CLOCK)


@allure.epic("Scene & Exploration")
@allure.feature("Scene state persistence")
class TestAllSceneDeltasLocationFilter:
    @allure.story("Location filtering")
    @allure.title("all_scene_deltas keeps each location's deltas under its own location_id")
    def test_filters_by_location(self):
        graph = KnowledgeGraph()
        record_scene_delta(graph, location_id=_TAVERN, delta_text="Window broken.")
        record_scene_delta(graph, location_id=_FORUM, delta_text="Statue toppled.")
        assert all_scene_deltas(graph).get(_TAVERN, []) == ["Window broken."]

    @allure.story("Tag filtering")
    @allure.title("all_scene_deltas ignores nodes that match the location but lack the scene_state tag")
    def test_ignores_non_scene_state_nodes(self):
        graph = KnowledgeGraph()
        # An ambient memory that happens to carry a location id but no scene_state tag.
        graph.add_node(
            KnowledgeNode(
                text="Someone muttered a rumour here.",
                scope=KnowledgeScope.LOCAL,
                source=KnowledgeSource.RUMOR,
                location_id=_TAVERN,
                tags=["rumour"],
            ),
        )
        record_scene_delta(graph, location_id=_TAVERN, delta_text="Window broken.")
        assert all_scene_deltas(graph) == {_TAVERN: ["Window broken."]}

    @allure.story("Empty graph")
    @allure.title("all_scene_deltas returns an empty mapping when no deltas have been recorded")
    def test_empty_graph(self):
        graph = KnowledgeGraph()
        assert all_scene_deltas(graph) == {}


@allure.epic("Scene & Exploration")
@allure.feature("Scene state persistence")
class TestAllSceneDeltas:
    @allure.story("Grouping")
    @allure.title("all_scene_deltas groups every scene_state delta by its location_id")
    def test_groups_by_location(self):
        graph = KnowledgeGraph()
        record_scene_delta(graph, location_id=_TAVERN, delta_text="Window broken.")
        record_scene_delta(graph, location_id=_TAVERN, delta_text="Door splintered.")
        record_scene_delta(graph, location_id=_FORUM, delta_text="Statue toppled.")
        grouped = all_scene_deltas(graph)
        assert set(grouped.keys()) == {_TAVERN, _FORUM}
        assert sorted(grouped[_TAVERN]) == ["Door splintered.", "Window broken."]
        assert grouped[_FORUM] == ["Statue toppled."]

    @allure.story("Grouping")
    @allure.title("all_scene_deltas skips scene_state nodes that are missing a location_id")
    def test_skips_unlocated_nodes(self):
        graph = KnowledgeGraph()
        graph.add_node(
            KnowledgeNode(
                text="Dangling delta with no location.",
                scope=KnowledgeScope.LOCAL,
                source=KnowledgeSource.FACT,
                tags=[SCENE_STATE_TAG],
            ),
        )
        record_scene_delta(graph, location_id=_TAVERN, delta_text="Window broken.")
        grouped = all_scene_deltas(graph)
        assert grouped == {_TAVERN: ["Window broken."]}


_WITNESS = make_uuid("witness-npc")


_ACTOR = make_uuid("acting-npc")


def _player(clock: float, text: str) -> SceneActionEntry:
    return SceneActionEntry(
        actor_kind=ActorKind.PLAYER,
        actor_uuid=make_uuid("player"),
        actor_name="Player",
        action_type="TALK",
        description=text,
        game_clock=clock,
    )


def _witnessed_event(clock: float, witness_uuids: list) -> SceneActionEntry:
    return SceneActionEntry(
        actor_kind=ActorKind.EVENT,
        actor_uuid=None,
        actor_name="",
        action_type="WITNESS",
        description="A blade is drawn.",
        game_clock=clock,
        metadata={"witness_ids": [str(uid) for uid in witness_uuids]},
    )


@allure.epic("NPC short-term memory")
@allure.feature("Presence-window scoping")
@allure.story("G4")
@allure.title("An NPC whose only appearance is an event's witness_ids resolves via the witness branch")
def test_witness_only_first_appearance() -> None:
    entries = [
        _player(1.0, "I greet the room."),
        _witnessed_event(1.0, [_WITNESS]),
        _player(2.0, "I leave."),
    ]

    assert _first_appearance_index(entries, _WITNESS) == 1
    # The whole first turn (clock 1.0) is in-scope: the start walks
    # back to the player utterance the NPC witnessed, not the event.
    assert _presence_start_index(entries, _WITNESS) == 0


@allure.epic("NPC short-term memory")
@allure.feature("Presence-window scoping")
@allure.story("G4")
@allure.title("The acting branch still resolves, and an absent NPC yields None")
def test_actor_branch_and_absent() -> None:
    acting = SceneActionEntry(
        actor_kind=ActorKind.NPC,
        actor_uuid=_ACTOR,
        actor_name="Marcus",
        action_type="ATTACK",
        description="Marcus lunges.",
        game_clock=3.0,
        significant=True,
    )
    entries = [_player(3.0, "I draw steel."), acting]

    assert _first_appearance_index(entries, _ACTOR) == 1
    assert _presence_start_index(entries, _ACTOR) == 0
    assert _first_appearance_index(entries, make_uuid("never-here")) is None
    assert _presence_start_index(entries, make_uuid("never-here")) is None


_TALK = "TALK"


_MOVE = "MOVE"


_NARRATOR = "narrator"


_SCENE_NUM = "scene_number"


def _route(action_type, *, delegate=(_NARRATOR,)):
    return {
        "action_type": action_type,
        "targets": [],
        "needs_clarification": False,
        "delegate_to": delegate,
    }


@allure.epic("Scene & Exploration")
@allure.feature("Scene tracking")
class TestSceneNumberInConversationLog:
    """conversation_log entries must include scene_number."""

    @allure.story("Conversation log scene number")
    @allure.title("Every conversation_log entry includes a scene_number field starting at 0")
    @pytest.mark.asyncio
    async def test_scene_number_in_log_entry(self):
        director = make_director(route_response=_route(_TALK))
        await director.act("hello")
        log = director._game_state.conversation_log
        assert len(log) == 1
        assert _SCENE_NUM in log[0]
        assert log[0][_SCENE_NUM] == 0

    @allure.story("Conversation log scene number")
    @allure.title("A MOVE action increments the scene_number stored on the resulting log entry")
    @pytest.mark.asyncio
    async def test_scene_number_increments_on_move(self):
        gs = make_game_state()
        director = make_director(game_state=gs, route_response=_route(_MOVE))
        await director.act("go north")
        log = gs.conversation_log
        assert len(log) == 1
        assert log[0][_SCENE_NUM] == 1

    @allure.story("Conversation log scene number")
    @allure.title("Multiple TALK turns without a MOVE all share the same scene_number in the log")
    @pytest.mark.asyncio
    async def test_multiple_turns_same_scene(self):
        gs = make_game_state()
        director = make_director(game_state=gs, route_response=_route(_TALK))
        await director.act("hello")
        await director.act("what news?")
        assert gs.conversation_log[0][_SCENE_NUM] == 0
        assert gs.conversation_log[1][_SCENE_NUM] == 0

    @allure.story("Conversation log scene number")
    @allure.title("TALK then MOVE then TALK produces scene_numbers 0, 1, 1 across successive log entries")
    @pytest.mark.asyncio
    async def test_scene_number_across_scenes(self):
        gs = make_game_state()

        director_talk = make_director(game_state=gs, route_response=_route(_TALK))
        await director_talk.act("hello")
        assert gs.conversation_log[0][_SCENE_NUM] == 0

        director_move = make_director(game_state=gs, route_response=_route(_MOVE))
        await director_move.act("go north")
        assert gs.conversation_log[1][_SCENE_NUM] == 1

        director_talk2 = make_director(game_state=gs, route_response=_route(_TALK))
        await director_talk2.act("look around")
        assert gs.conversation_log[2][_SCENE_NUM] == 1


@allure.epic("Scene & Exploration")
@allure.feature("Scene tracking")
class TestSceneToRowConverter:
    """scene_to_row must include scene_number."""

    @allure.story("Scene converter")
    @allure.title("scene_to_row defaults scene_number to 0 when it is not explicitly provided")
    def test_default_scene_number_zero(self):
        scene = Scene(location_id=make_uuid("market"), description="A market.")
        row = scene_to_row(scene, "gs-1")
        assert row[_SCENE_NUM] == 0

    @allure.story("Scene converter")
    @allure.title("scene_to_row forwards an explicit scene_number and is_current flag onto the ORM row")
    def test_explicit_scene_number(self):
        scene = Scene(location_id=make_uuid("docks"), description="The docks.")
        row = scene_to_row(scene, "gs-1", is_current=True, scene_number=3)
        assert row[_SCENE_NUM] == 3
        assert row["is_current"] is True

    @allure.story("Scene converter")
    @allure.title(
        "A scene_to_row conversion result includes id, game_state_id, scene_number, location_id, and npcs_present"
    )
    def test_row_has_scene_and_location_keys(self):
        scene = Scene(
            location_id=make_uuid("forum"),
            description="The forum.",
            npcs_present=[SceneNPC(role="guard")],
            points_of_interest=["fountain"],
        )
        row = scene_to_row(scene, "gs-1", scene_number=1)
        expected = {"id", "game_state_id", _SCENE_NUM, "location_id", "npcs_present"}
        assert expected.issubset(row.keys())


@allure.epic("Scene & Exploration")
@allure.feature("Scene tracking")
class TestAdminScenesRoute:
    """Admin router must register the /scenes endpoint."""

    @allure.story("Admin endpoint registration")
    @allure.title("The admin router registers the /admin/api/sessions/{id}/scenes route")
    def test_scenes_route_registered(self):
        from interfaces.admin import router

        assert "/admin/api/sessions/{id}/scenes" in {route.path for route in router.routes}
