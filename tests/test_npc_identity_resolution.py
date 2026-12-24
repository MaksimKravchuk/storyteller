"""Tests for NPC identity resolution across encounters."""

from __future__ import annotations

from unittest.mock import AsyncMock

import allure
import pytest

from cast.director import world_effects as _world_effects
from cast.director.dialogue import DialogueHandler
from cast.schemas import world_effect as _world_effect
from db.converters.knowledge import knowledge_node_to_row, row_to_knowledge_node
from knowledge.graph import KnowledgeGraph
from knowledge.memory import MemoryEvent, MemoryManager
from knowledge.node import CanonSource, KnowledgeNode, KnowledgeScope, KnowledgeSource
from knowledge.query import KnowledgeQueryEngine
from tests._cast_helpers import build_stage, memory_manager_with_stub_llm, seat_graph_actors, stub_world_reactor
from tests._memory_helpers import attach_memory
from tests.director_helpers import make_mock_actor, make_uuid

pytestmark = [allure.epic("Memory & Persistence"), allure.feature("Identity resolution")]


_HOLDER_A = make_uuid("npc-marcus")
_HOLDER_B = make_uuid("npc-cassia")
_BOB = make_uuid("npc-bob")
_OTHER = make_uuid("npc-other")
_FORUM = make_uuid("forum")
_GAME_STATE_ID = "game-state-1"
_STRANGER_MEMORY = "the stranger asked me about the forum"
_OTHER_MEMORY = "the priest blessed the merchants today"


class TestKnowledgeNodeSubjectIdField:
    @allure.story("Field round-trip")
    @allure.title("KnowledgeNode.subject_id round-trips through the knowledge_nodes DB row converter")
    def test_subject_id_round_trips_through_db_converter(self):
        node = KnowledgeNode(
            text="seen with Bob",
            scope=KnowledgeScope.LOCAL,
            source=KnowledgeSource.PERSONAL_EXPERIENCE,
            subject_id=_BOB,
        )
        row = knowledge_node_to_row(node, _GAME_STATE_ID)
        restored = row_to_knowledge_node(row)
        assert restored.subject_id == _BOB

    @allure.story("Field round-trip")
    @allure.title("Anonymous memories serialise to a NULL subject_id row column")
    def test_anonymous_memory_serialises_subject_id_as_null(self):
        node = KnowledgeNode(text="anonymous memory")
        row = knowledge_node_to_row(node, _GAME_STATE_ID)
        assert row["subject_id"] is None
        restored = row_to_knowledge_node(row)
        assert restored.subject_id is None


@allure.story("Subject stamping at creation")
class TestMemoryManagerStampsSubjectId:
    @allure.title("create_memory_from_event stamps subject_id on the shared LOCAL node every witness sees")
    def test_local_event_stamps_subject_id_on_every_witness(self):
        graph = KnowledgeGraph()
        manager = MemoryManager(graph=graph, llm_client=AsyncMock())

        memory_result = manager.create_memory_from_event(
            MemoryEvent(
                event_description="Bob handed me a coin",
                witness_ids=[_HOLDER_A, _HOLDER_B],
                scope=KnowledgeScope.LOCAL,
                location_id=_FORUM,
                game_time=1.0,
                subject_id=_BOB,
            ),
        )

        # Co-witnesses share one canonical PERSONAL_EXPERIENCE node, so the
        # subject_id must land on that single node and both witnesses must
        # surface the same memory via personal_memories_for.
        assert memory_result.canonical_id is not None
        assert memory_result.all_ids == (memory_result.canonical_id,)
        canonical = graph.get_node(memory_result.canonical_id)
        assert canonical is not None
        assert canonical.subject_id == _BOB
        for witness_id in (_HOLDER_A, _HOLDER_B):
            assert [mem.uuid for mem in graph.personal_memories_for(witness_id)] == [memory_result.canonical_id]

    @allure.title("create_memory_from_event stamps subject_id on the broadcast node and per-witness copies for CITY")
    def test_broadcast_event_stamps_subject_id_on_every_node(self):
        graph = KnowledgeGraph()
        manager = MemoryManager(graph=graph, llm_client=AsyncMock())

        memory_result = manager.create_memory_from_event(
            MemoryEvent(
                event_description="Bob shouted at the prefect",
                witness_ids=[_HOLDER_A],
                scope=KnowledgeScope.CITY,
                location_id=_FORUM,
                game_time=1.0,
                subject_id=_BOB,
            ),
        )

        assert len(memory_result.all_ids) == 2
        for node_id in memory_result.all_ids:
            node = graph.get_node(node_id)
            assert node is not None
            assert node.subject_id == _BOB

    @allure.title("Omitting subject_id on the MemoryEvent leaves the resulting nodes anonymous")
    def test_omitting_subject_leaves_nodes_anonymous(self):
        graph = KnowledgeGraph()
        manager = MemoryManager(graph=graph, llm_client=AsyncMock())

        memory_result = manager.create_memory_from_event(
            MemoryEvent(
                event_description="something happened",
                witness_ids=[_HOLDER_A],
                scope=KnowledgeScope.LOCAL,
                location_id=_FORUM,
                game_time=1.0,
            ),
        )

        assert memory_result.canonical_id is not None
        node = graph.get_node(memory_result.canonical_id)
        assert node is not None
        assert node.subject_id is None

    @pytest.mark.asyncio
    @allure.title("summarize_interactions_batch stamps subject_id onto the summarised personal memory")
    async def test_summarize_batch_stamps_subject_id(self):
        graph = KnowledgeGraph()
        graph.register_actor_node(_HOLDER_A, label="Marcus")
        manager = memory_manager_with_stub_llm(graph)

        await manager.summarize_interactions_batch(
            [(_HOLDER_A, "player: hi\nMarcus: hail")],
            game_time=2.0,
            subject_id=_BOB,
        )

        memories = graph.personal_memories_for(_HOLDER_A)
        assert len(memories) == 1
        assert memories[0].subject_id == _BOB


@allure.story("get_memories_about_subject")
class TestGetMemoriesAboutSubject:
    @allure.title("get_memories_about_subject returns only the holder's memories tagged with the subject")
    def test_returns_only_subject_memories(self):
        graph = KnowledgeGraph()
        graph.register_actor_node(_HOLDER_A, label="Marcus")
        bob_memory = attach_memory(
            graph, _HOLDER_A, "Bob smiled", canon=CanonSource.SESSION, timestamp=1.0, subject_id=_BOB
        )
        attach_memory(graph, _HOLDER_A, "the priest spoke", canon=CanonSource.SESSION, timestamp=2.0, subject_id=_OTHER)
        attach_memory(graph, _HOLDER_A, "anonymous moment", canon=CanonSource.SESSION, timestamp=3.0)

        engine = KnowledgeQueryEngine(graph)
        memories = engine.get_memories_about_subject(_HOLDER_A, _BOB)

        assert [memory.uuid for memory in memories] == [bob_memory.uuid]

    @allure.title("get_memories_about_subject does not return another holder's memories about the same subject")
    def test_excludes_other_holders(self):
        graph = KnowledgeGraph()
        graph.register_actor_node(_HOLDER_A, label="Marcus")
        graph.register_actor_node(_HOLDER_B, label="Cassia")
        attach_memory(graph, _HOLDER_B, "Bob bought wine", canon=CanonSource.SESSION, timestamp=1.0, subject_id=_BOB)

        engine = KnowledgeQueryEngine(graph)
        assert engine.get_memories_about_subject(_HOLDER_A, _BOB) == []


def _subjects(gs, holder) -> list:
    return [memory.subject_id for memory in KnowledgeQueryEngine(gs.knowledge_graph).get_memories_held_by(holder)]


_MARCUS = (_HOLDER_A, "Marcus", "legionary")


@pytest.mark.asyncio
class TestSubjectStampingConsumerSeams:
    """Reads the persisted node at each wiring site, not just the producer kwarg."""

    @allure.story("Dialogue consumer seam")
    @allure.title("handle_dialogue persists a personal memory whose subject_id is the player's UUID")
    async def test_dialogue_summary_subject_is_player(self):
        gs, _ = seat_graph_actors(_MARCUS)
        handler = DialogueHandler(
            gs,
            {_HOLDER_A: make_mock_actor("Hail, traveller.")},
            memory_manager_with_stub_llm(gs.knowledge_graph),
        )

        await handler.handle_dialogue("greetings", ["Marcus"])

        assert _subjects(gs, _HOLDER_A) == [gs.player.uuid]
        assert gs.player.uuid != _HOLDER_A

    @allure.story("Co-witness consumer seam")
    @allure.title("Co-witness broadcast persists a memory whose subject_id is the player's UUID")
    async def test_cowitness_memory_subject_is_player(self):
        gs, _ = seat_graph_actors(_MARCUS, (_HOLDER_B, "Cassia", "innkeeper"))
        handler = DialogueHandler(
            gs,
            {_HOLDER_A: make_mock_actor("I will report this.")},
            memory_manager_with_stub_llm(gs.knowledge_graph),
        )

        await handler.handle_dialogue("a confession", ["Marcus"])

        assert _subjects(gs, _HOLDER_B) == [gs.player.uuid]

    @allure.story("Object-interaction consumer seam")
    @allure.title("apply_world_effects persists a witness memory whose subject_id is the player's UUID")
    async def test_object_interaction_witness_subject_is_player(self):
        gs, _ = seat_graph_actors((_HOLDER_A, "Livia", "innkeeper"))
        reactor = stub_world_reactor(
            _world_effect.WorldEffect(narration="Glass shatters.", delta="The front window is broken."),
        )
        stage = build_stage(
            gs,
            memory_manager=MemoryManager(graph=gs.knowledge_graph, llm_client=AsyncMock()),
            world_reactor=reactor,
        )

        await _world_effects.apply_world_effects(stage, ["window"], "break the window")

        assert _subjects(gs, _HOLDER_A) == [gs.player.uuid]
