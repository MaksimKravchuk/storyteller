"""Scene-state persistence helpers.

Persistent object deltas (broken windows, lit torches) are LOCAL / FACT / SESSION ``KnowledgeNode``s
tagged ``scene_state``, so the Dramaturge and Scene Builder read world state from one place.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from knowledge.node import (
    CanonSource,
    KnowledgeNode,
    KnowledgeScope,
    KnowledgeSource,
)
from models.game_state import INITIAL_GAME_CLOCK

if TYPE_CHECKING:
    from knowledge.graph import KnowledgeGraph

SCENE_STATE_TAG = "scene_state"


def record_scene_delta(
    graph: KnowledgeGraph,
    *,
    location_id: UUID,
    delta_text: str,
    game_time: float = INITIAL_GAME_CLOCK,
) -> UUID:
    """Write a persistent scene-state delta for ``location_id``; return the new node's UUID."""
    node = KnowledgeNode(
        text=delta_text,
        scope=KnowledgeScope.LOCAL,
        source=KnowledgeSource.FACT,
        canon=CanonSource.SESSION,
        location_id=location_id,
        timestamp=game_time,
        tags=[SCENE_STATE_TAG, str(location_id)],
    )
    return graph.add_node(node)


def all_scene_deltas(graph: KnowledgeGraph) -> dict[UUID, list[str]]:
    """Return every ``scene_state`` delta grouped by ``location_id``.

    The Scene Builder injects them all because it does not know the target location before the LLM call.
    """
    grouped: dict[UUID, list[str]] = {}
    for node in graph.all_nodes():
        if SCENE_STATE_TAG not in node.tags or node.location_id is None:
            continue
        grouped.setdefault(node.location_id, []).append(node.text)
    return grouped
