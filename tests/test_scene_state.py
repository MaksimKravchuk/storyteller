"""Tests for knowledge.scene_state — scene-delta read/write helpers (KER-13).

These exercise the graph-side persistence layer used by the INTERACT-
with-object path. ``record_scene_delta`` writes LOCAL/FACT/SESSION
nodes tagged ``scene_state`` + ``location_id``; the query helpers
read them back filtered by location or grouped by location.
"""

from __future__ import annotations

import allure
import pytest

from knowledge.graph import KnowledgeGraph
from knowledge.node import CanonSource, KnowledgeNode, KnowledgeScope, KnowledgeSource
from knowledge.scene_consolidation import _presence_start_index
from knowledge.scene_state import SCENE_STATE_TAG, all_scene_deltas, record_scene_delta
from models.game_state import INITIAL_GAME_CLOCK
from models.scene_action_log import ActorKind, SceneActionEntry
from tests._uuid_helpers import make_uuid
from tests.director_helpers import make_director, make_game_state

_TAVERN = make_uuid("tavern")
_FORUM = make_uuid("forum")


@allure.epic("Scene & Exploration")
@allure.feature("Scene state persistence")
@allure.story("Node attributes")
class TestRecordSceneDelta:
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
@allure.story("Grouping")
class TestAllSceneDeltas:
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

    assert _presence_start_index(entries, _ACTOR) == 0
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
@allure.story("Conversation log scene number")
@pytest.mark.asyncio
class TestSceneNumberInConversationLog:
    """conversation_log entries must include scene_number."""

    @allure.title("TALK then MOVE then TALK produces scene_numbers 0, 1, 1 across successive log entries")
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
