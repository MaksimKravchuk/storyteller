"""Actor memory selection and non-personal knowledge formatting."""

from __future__ import annotations

from typing import Any

from cast.npc.goals import select_active_goal
from knowledge.node import KnowledgeNode, KnowledgeSource
from knowledge.query import KnowledgeQueryEngine
from models.game_state import GameState
from models.npc_card import NPCCard

# Prompt order and line prefix per source; any other source comes last, unmarked.
_SOURCE_ORDER = (KnowledgeSource.FACT, KnowledgeSource.HEARSAY, KnowledgeSource.RUMOR)
_SOURCE_PREFIXES = {
    KnowledgeSource.RUMOR: "[Rumour] ",
    KnowledgeSource.HEARSAY: "[Heard from someone] ",
}


def format_accessible_knowledge(knowledge_query: KnowledgeQueryEngine, npc: NPCCard) -> str:
    """Render non-personal knowledge for the Actor prompt."""
    nodes = [
        node
        for node in knowledge_query.query(knowledge_query.build_npc_filter(npc))
        if node.source != KnowledgeSource.PERSONAL_EXPERIENCE
    ]
    nodes.sort(key=lambda node: _SOURCE_ORDER.index(node.source) if node.source in _SOURCE_ORDER else 99)
    lines = [f"- {_SOURCE_PREFIXES.get(node.source, '')}{node.text}" for node in nodes]
    return "\n".join(lines) or "You don't have any specific knowledge about this topic."


def select_actor_memories(
    npc: NPCCard,
    knowledge_query: KnowledgeQueryEngine,
    context: dict[str, Any],
    limit: int = 5,
) -> list[KnowledgeNode]:
    """Return the memories an Actor prompt should recall, most relevant first.

    Goal target first, then visible items, the player and ``memory_concept_tags``,
    backfilled with past observations and memories about no one in particular.
    With none of those, any held memory will do.
    """
    game_state: GameState | None = context.get("game_state")
    subjects = [game_state.player.uuid] if game_state else []
    subjects[:0] = context.get("observed_items", [])
    goal = select_active_goal(npc) if context.get("is_npc_turn") else None
    if goal is not None and goal.target_uuid is not None:
        subjects.insert(0, goal.target_uuid)
    scoped = [
        memory for subject in subjects for memory in knowledge_query.get_memories_about_subject(npc.uuid, subject)
    ]
    for tag in context.get("memory_concept_tags", ()):
        scoped += knowledge_query.get_memories_about_concept(npc.uuid, tag)
    if not scoped:
        return knowledge_query.get_memories_held_by(npc.uuid, limit=limit)
    backfill = [
        memory
        for memory in knowledge_query.get_memories_held_by(npc.uuid, limit=None)
        if memory.subject_id is None or "item_observation" in memory.tags
    ]
    return list({memory.uuid: memory for memory in scoped + backfill}.values())[:limit]
