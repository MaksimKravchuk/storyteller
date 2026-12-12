"""Rumour propagation — transmits CITY+ events to non-witness NPCs.

Runs at scene-change boundaries (called from
``cast.director_execution.PlanExecutor`` after events are processed).
For each completed event with ``scope >= CITY`` that has at least one
witness, every non-witness NPC sharing the event's city receives a
private HEARSAY ``KnowledgeNode``; the node carries a ``TOLD_BY`` edge
back to the originating witness so the chain of transmission is
preserved in the graph.

The hearsay node is LOCAL-scoped at the recipient NPC's current
location, which lets the existing
``KnowledgeQueryEngine.passes_location`` filter gate it to that NPC
without any query-engine changes.

This module also owns the two primitives shared with departure-memory
preservation (:mod:`knowledge.memory_preservation`): the LOCAL
``HEARSAY`` node write (:func:`fan_out_hearsay` — one audit point for the node shape and
``TOLD_BY`` metadata, since the query engine's ``[Heard from someone] ``
prefix keys off ``source == HEARSAY``) and the city-scope walk
(:func:`non_witness_city_npcs`) that restricts listeners to the event's
city without leaking a rumour into other cities.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

from knowledge.node import (
    CanonSource,
    EdgeType,
    KnowledgeNode,
    KnowledgeScope,
    KnowledgeSource,
)

if TYPE_CHECKING:
    from knowledge.graph import KnowledgeGraph
    from models.game_state import GameState
    from models.location import Location
    from timeline.event import GameEvent


_PROPAGATING_SCOPES = frozenset(("city", "region", "country", "world"))
_CITY_LOCATION_TYPE = "city"


def propagate_rumors(
    graph: KnowledgeGraph,
    game_state: GameState,
    events: list[GameEvent],
) -> list[UUID]:
    """Transmit CITY+ events to non-witness NPCs in the same city.

    For each eligible event, a HEARSAY ``KnowledgeNode`` is added for
    every non-witness NPC that shares the event's city, together with
    a ``TOLD_BY`` edge from the new node back to the originating
    witness. LOCAL-scope events and events without witnesses are
    skipped.

    Returns the list of created HEARSAY node UUIDs so the caller can
    log or assert over them.
    """
    created_ids: list[UUID] = []
    for event in events:
        created_ids.extend(_spread_event(graph, game_state, event))
    return created_ids


def _spread_event(graph: KnowledgeGraph, game_state: GameState, event: GameEvent) -> list[UUID]:
    """Fan one eligible event out to same-city non-witnesses; ``[]`` when ineligible.

    The first witness at the event's location becomes the ``TOLD_BY`` source.
    """
    if not event.location_id or event.scope not in _PROPAGATING_SCOPES:
        return []
    witness_list = witnesses_at(game_state, event.location_id)
    if not witness_list:
        return []
    return fan_out_hearsay(
        graph,
        event.on_complete_description or event.name,
        witness_list[0],
        game_state.game_clock,
        non_witness_city_npcs(game_state, event.location_id, witness_list),
    )


def fan_out_hearsay(
    graph: KnowledgeGraph,
    text: str,
    told_by: UUID,
    game_time: float,
    recipients: list[tuple[UUID, UUID]],
) -> list[UUID]:
    """Write one ``LOCAL`` ``HEARSAY`` node of *text* per ``(recipient_id, recipient_location)`` pair.

    The recipient NPC does not get a direct edge to the node — the
    ``LOCAL`` scope + recipient location is enough for
    :class:`knowledge.query.KnowledgeQueryEngine` to surface it in that
    NPC's context. The only edge written is a ``TOLD_BY`` provenance link
    from the new node back to ``told_by`` (the original witness/source),
    carrying ``recipient_id`` in its metadata so tests and callers can
    trace "who heard this" without overloading the ``WITNESSED`` edge type.
    """
    created_ids: list[UUID] = []
    for recipient_id, recipient_location in recipients:
        hearsay_id = graph.add_node(
            KnowledgeNode(
                text=text,
                scope=KnowledgeScope.LOCAL,
                source=KnowledgeSource.HEARSAY,
                canon=CanonSource.SESSION,
                location_id=recipient_location,
                timestamp=game_time,
            ),
        )
        graph.add_edge(hearsay_id, told_by, EdgeType.TOLD_BY, metadata={"recipient_id": recipient_id})
        created_ids.append(hearsay_id)
    return created_ids


def witnesses_at(game_state: GameState, location_id: UUID | None, exclude_id: UUID | None = None) -> list[UUID]:
    """Return NPC UUIDs currently present at ``location_id``, minus ``exclude_id``."""
    location = None if location_id is None else game_state.locations.get(location_id)
    if location is None:
        return []
    return [npc_id for npc_id in location.npcs_present if npc_id != exclude_id]


def non_witness_city_npcs(
    game_state: GameState,
    event_location_id: UUID,
    witness_ids: list[UUID],
) -> list[tuple[UUID, UUID]]:
    """Return ``(npc_id, location_id)`` pairs for same-city non-witnesses.

    NPCs at the event's own location are treated as witnesses (whether
    or not they are listed in ``witness_ids``) and always excluded —
    they see the event first-hand in the scene.
    """
    ctx = _ListenerContext(
        city_ids=_same_city_locations(game_state.locations, event_location_id),
        witness_set=set(witness_ids),
        event_location_id=event_location_id,
    )
    return [
        (npc_id, location_id)
        for npc_id, npc in game_state.npcs.items()
        for location_id in (npc.location_id,)
        if location_id is not None and ctx.accepts(npc_id, location_id)
    ]


@dataclass(frozen=True)
class _ListenerContext:
    """Bundles the shared filter inputs for ``accepts()``."""

    city_ids: set[UUID]
    witness_set: set[UUID]
    event_location_id: UUID

    def accepts(self, npc_id: UUID, npc_location: UUID) -> bool:
        if npc_id in self.witness_set:
            return False
        if npc_location == self.event_location_id:
            return False
        return npc_location in self.city_ids


def _same_city_locations(
    locations: dict[UUID, Location],
    event_location_id: UUID,
) -> set[UUID]:
    """Return every location_id that shares a city with ``event_location_id``."""
    return _reachable_descendants(locations, _city_root(locations, event_location_id))


def _city_root(locations: dict[UUID, Location], location_id: UUID) -> UUID:
    """Walk up ``parent_location_id`` to the first city, or the topmost node."""
    current = location_id
    visited: set[UUID] = set()
    while current in locations and current not in visited:
        visited.add(current)
        node = locations[current]
        if node.location_type == _CITY_LOCATION_TYPE or node.parent_location_id is None:
            return current
        current = node.parent_location_id
    return location_id


def _reachable_descendants(locations: dict[UUID, Location], root_id: UUID) -> set[UUID]:
    """Return ``{root_id}`` plus every location whose parent chain reaches root."""
    reachable = {root_id}
    changed = True
    while changed:
        changed = False
        for loc_id, loc in locations.items():
            if loc_id not in reachable and loc.parent_location_id in reachable:
                reachable.add(loc_id)
                changed = True
    return reachable
