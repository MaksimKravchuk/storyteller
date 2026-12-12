"""Structured memory slots and the shared event-memory node writer.

Memory nodes carry an optional ``subject``/``object``/``action``/``outcome``
quadruple alongside their free-text summary so downstream dedup,
querying, and contradiction detection can match on structured metadata
instead of re-parsing prose. Empty slots default to ``None`` so the
bundle remains a no-op for historical Wikipedia facts and other sites
without a clear actor.

:func:`write_event_memory` is the single writer for witnessed events —
used by :meth:`knowledge.memory.MemoryManager.create_memory_from_event`
and by effect-driven witness memories in :mod:`timeline.effect_memory`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any
from uuid import UUID

from loguru import logger

from models.game_state import INITIAL_GAME_CLOCK

from knowledge import charge as charge_presets, node as _node, salience as salience_presets
from knowledge.graph import KnowledgeGraph


@dataclass(frozen=True)
class MemorySlots:
    """Structured metadata attached to a memory node.

    All four fields default to ``None`` so callers can populate only the
    slots they have. The free-text summary on the ``KnowledgeNode``
    remains the primary display surface.
    """

    subject: str | None = None
    object: str | None = None
    action: str | None = None
    outcome: str | None = None


EMPTY_SLOTS = MemorySlots()


@dataclass(frozen=True)
class MemoryEventResult:
    """Outcome of :func:`write_event_memory`.

    ``canonical_id`` is the broadcast node for non-LOCAL scopes, the
    shared ``PERSONAL_EXPERIENCE`` node for LOCAL, and ``None`` only
    when no nodes were created. ``all_ids`` carries every created
    node id in creation order:

    * LOCAL with witnesses: ``(shared_personal_id,)``
    * LOCAL with no witnesses: ``()``
    * non-LOCAL with witnesses: ``(broadcast_id, shared_personal_id)``
    * non-LOCAL with no witnesses: ``(broadcast_id,)`` — the wider
      rumor/fact still goes in even when nobody saw it first-hand.
    """

    canonical_id: UUID | None
    all_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class MemoryEvent:
    """Inputs for :func:`write_event_memory`.

    ``salience`` defaults to the neutral preset; combat / overheard /
    event sites pick a tuned value from :mod:`knowledge.salience`.
    ``slots`` carries the optional structured subject/object/action/outcome
    quadruple. ``subject_id`` is the canonical UUID of the entity the
    resulting nodes are *about* — distinct from ``slots.subject``
    (free-text name) — so a later
    :meth:`KnowledgeGraph.resolve_subject_identity` lookup can find
    every memory tagged with the same person across encounters.
    ``tags`` are concept identifiers (e.g. ``light_without_flame``,
    ``image_capture``) that let downstream queries find every memory
    referencing the same abstract idea.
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

    Co-witnesses share a single ``PERSONAL_EXPERIENCE`` node — one
    ``WITNESSED`` edge per witness rather than one node per witness —
    so a scene with N bystanders adds 1 node and N edges. Per-witness
    state (e.g. departure-propagation idempotency) lives on the
    WITNESSED edge so the canonical node stays immutable across
    co-witnesses. ``event.slots`` flow onto both nodes so downstream
    dedup can match on structured fields.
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
