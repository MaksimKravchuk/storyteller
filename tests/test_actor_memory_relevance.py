"""Tests for Actor-side memory relevance selection."""

from __future__ import annotations

import allure

from cast.performers.actor_memory import select_actor_memories
from knowledge.graph import KnowledgeGraph
from knowledge.query import KnowledgeQueryEngine
from models.game_state import GameState, PlayerState
from models.npc_card import NPCCard
from models.setting import Setting
from tests._memory_helpers import attach_memory
from tests._uuid_helpers import make_uuid

pytestmark = [allure.epic("NPC Interaction"), allure.feature("Actor memory relevance")]

_ACTOR_ID = make_uuid("actor-memory-actor")
_PLAYER_ID = make_uuid("actor-memory-player")
_TARGET_ID = make_uuid("actor-memory-target")
_OTHER_ID = make_uuid("actor-memory-other")


def _state_with_actor() -> tuple[GameState, NPCCard, KnowledgeGraph]:
    graph = KnowledgeGraph()
    graph.register_actor_node(_ACTOR_ID, label="Aulus")
    actor = NPCCard(
        uuid=_ACTOR_ID,
        name="Aulus",
        occupation="guard",
        biography="A veteran guard.",
    )
    state = GameState(
        setting=Setting(name="Rome", time_period="AD 64", region="Italia", summary=""),
        knowledge_graph=graph,
        player=PlayerState(uuid=_PLAYER_ID, name="Player"),
        npcs={_ACTOR_ID: actor},
    )
    return state, actor, graph


class TestActorMemorySelection:
    @allure.story("Concept relevance")
    @allure.title("Concept tags add matches, dedupe duplicate memories, and cap the result at five")
    def test_concept_tags_add_matches_dedupe_and_cap_to_five(self):
        state, actor, graph = _state_with_actor()
        duplicate = attach_memory(
            graph,
            _ACTOR_ID,
            "The player used light without flame.",
            timestamp=20.0,
            salience=0.9,
            subject_id=state.player.uuid,
            tags=["light_without_flame"],
        )
        for idx in range(6):
            attach_memory(
                graph,
                _ACTOR_ID,
                "Concept memory {0}".format(idx),
                timestamp=float(idx),
                salience=0.8,
                tags=["light_without_flame"],
            )

        selected = select_actor_memories(
            actor,
            KnowledgeQueryEngine(graph),
            {"game_state": state, "memory_concept_tags": ["light_without_fire"]},
        )

        selected_ids = [memory.uuid for memory in selected]
        assert len(selected_ids) == 5
        assert len(selected_ids) == len(set(selected_ids))
        assert selected_ids.count(duplicate.uuid) == 1
