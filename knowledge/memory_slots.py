"""Structured memory slots and :func:`write_event_memory`, the single writer for witnessed events.

Slots (``subject``/``object``/``action``/``outcome``) let dedup and queries match structured
metadata instead of re-parsing prose.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any
from uuid import UUID

from loguru import logger

from knowledge import charge as charge_presets
from knowledge import node as _node
from knowledge import salience as salience_presets
from knowledge.graph import KnowledgeGraph
from models.game_state import INITIAL_GAME_CLOCK


@dataclass(frozen=True)
class MemorySlots:
    """Optional structured metadata attached to a memory node."""

    subject: str | None = None
    object: str | None = None
    action: str | None = None
    outcome: str | None = None


EMPTY_SLOTS = MemorySlots()


@dataclass(frozen=True)
class MemoryEventResult:
    """Outcome of :func:`write_event_memory`.

    ``all_ids`` is ``(broadcast_id?, shared_personal_id?)`` in creation order; ``canonical_id`` is
    its first entry, or ``None`` when nothing was created.
    """

    canonical_id: UUID | None
    all_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class MemoryEvent:
    """Inputs for :func:`write_event_memory`.

    ``subject_id`` is the canonical UUID the memory is about (``slots.subject`` is just a name);
    ``tags`` are concept identifiers such as ``light_without_flame``.
    """

    event_description: str
    witness_ids: list[UUID]
    scope: _node.KnowledgeScope
    location_id: UUID | None = None
    game_time: float = INITIAL_GAME_CLOCK
    salience: float = salience_presets.DEFAULT
    slots: MemorySlots = EMPTY_SLOTS
    subject_id: UUID | None = None
    tags: list[str] = field(default_factory=list)
    valence: float = charge_presets.NEUTRAL.base_valence
    charge_intensity: float = charge_presets.NEUTRAL.base_intensity
    charge_category: str = charge_presets.NEUTRAL.category


def write_event_memory(graph: KnowledgeGraph, event: MemoryEvent) -> MemoryEventResult:
    """Write a witnessed event: a wider rumor/fact node (non-LOCAL) + one shared personal node.

    Co-witnesses share one ``PERSONAL_EXPERIENCE`` node with a ``WITNESSED`` edge each; per-witness
    state lives on the edge.
    """
    created: list[UUID] = []
    if event.scope != _node.KnowledgeScope.LOCAL:
        is_fact = event.scope >= _node.KnowledgeScope.COUNTRY
        source = _node.KnowledgeSource.FACT if is_fact else _node.KnowledgeSource.RUMOR
        broadcast = _event_node(event, scope=event.scope, source=source)
        created.append(graph.add_node(broadcast))
    if event.witness_ids:
        personal_id = graph.add_node(
            _event_node(
                event,
                scope=_node.KnowledgeScope.LOCAL,
                source=_node.KnowledgeSource.PERSONAL_EXPERIENCE,
                valence=event.valence,
                charge_intensity=event.charge_intensity,
                charge_category=event.charge_category,
            ),
        )
        _link_witnesses(graph, event.witness_ids, personal_id)
        created.append(personal_id)
    return MemoryEventResult(canonical_id=created[0] if created else None, all_ids=tuple(created))


def _event_node(event: MemoryEvent, **overrides: Any) -> _node.KnowledgeNode:
    return _node.KnowledgeNode(
        text=event.event_description,
        canon=_node.CanonSource.SESSION,
        location_id=event.location_id,
        timestamp=event.game_time,
        salience=event.salience,
        subject_id=event.subject_id,
        tags=list(event.tags),
        **asdict(event.slots),
        **overrides,
    )


def _link_witnesses(graph: KnowledgeGraph, witness_ids: list[UUID], node_id: UUID) -> None:
    for witness_id in witness_ids:
        if witness_id not in graph.digraph:
            logger.error(
                "WITNESSED edge for unregistered witness {} on memory {}; "
                "auto-creating a phantom actor node (graph pollution) — "
                "NPC registration is out of sync",
                witness_id,
                node_id,
            )
        graph.add_edge(witness_id, node_id, _node.EdgeType.WITNESSED)
