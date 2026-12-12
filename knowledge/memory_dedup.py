"""Per-NPC personal-memory dedup for the dialogue summariser's near-paraphrases.

The Jaccard threshold is empirically tuned; ``test_memory_manager.py`` pins its boundary cases.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from knowledge.graph import KnowledgeGraph
    from knowledge.node import KnowledgeNode

_DEDUP_JACCARD_THRESHOLD = 0.65
_TOKEN_PATTERN = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> frozenset[str]:
    return frozenset(_TOKEN_PATTERN.findall(text.lower()))


def _jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    """Jaccard similarity. Caller must guarantee at least one side is non-empty."""
    return len(left & right) / len(left | right)


def find_near_duplicate_memory(graph: KnowledgeGraph, npc_id: UUID, new_text: str) -> KnowledgeNode | None:
    """Return the first personal memory of *npc_id* near-identical to *new_text*, else ``None``.

    Returns the node (not a bool) so the caller can upgrade its charge in place.
    """
    new_tokens = _tokenize(new_text)
    if not new_tokens:
        return None
    for existing in graph.personal_memories_for(npc_id):
        if _jaccard(new_tokens, _tokenize(existing.text)) >= _DEDUP_JACCARD_THRESHOLD:
            return existing
    return None
