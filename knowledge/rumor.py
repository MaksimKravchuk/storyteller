"""Rumour propagation — transmits CITY+ events to same-city non-witness NPCs at scene change.

Each listener gets a LOCAL ``HEARSAY`` node at its own location (so the existing location filter
gates it) with a ``TOLD_BY`` edge back to the witness. :func:`fan_out_hearsay` and
:func:`non_witness_city_npcs` are shared with :mod:`knowledge.memory_preservation`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from knowledge.node import CanonSource, EdgeType, KnowledgeNode, KnowledgeScope, KnowledgeSource

if TYPE_CHECKING:
    from knowledge.graph import KnowledgeGraph
    from models.game_state import GameState
    from models.location import Location
    from timeline.event import GameEvent


_PROPAGATING_SCOPES = frozenset(("city", "region", "country", "world"))


def propagate_rumors(
    graph: KnowledgeGraph,
    game_state: GameState,
    events: list[GameEvent],
) -> list[UUID]:
    """Transmit CITY+ events to same-city non-witnesses; return new HEARSAY node ids.

    The first witness at the event's location becomes the ``TOLD_BY`` source; no witness, no rumor.
    """
    created_ids: list[UUID] = []
    for event in events:
        if event.location_id is None or event.scope not in _PROPAGATING_SCOPES:
            continue
        witness_ids = witnesses_at(game_state, event.location_id)
        if not witness_ids:
            continue
        created_ids.extend(
            fan_out_hearsay(
                graph,
                event.on_complete_description or event.name,
                witness_ids[0],
                game_state.game_clock,
                non_witness_city_npcs(game_state, event.location_id, witness_ids),
            )
        )
    return created_ids


def fan_out_hearsay(
    graph: KnowledgeGraph,
    text: str,
    told_by: UUID,
    game_time: float,
    recipients: list[tuple[UUID, UUID]],
) -> list[UUID]:
    """Write one ``LOCAL`` ``HEARSAY`` node of *text* per ``(recipient_id, recipient_location)`` pair.

    Scope + location surface it to the recipient; the only edge is ``TOLD_BY`` -> *told_by*,
    carrying ``recipient_id`` in its metadata.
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

    NPCs at the event's own location count as witnesses even when absent from ``witness_ids``.
    """
    locations = game_state.locations
    city_ids = _reachable_descendants(locations, _city_root(locations, event_location_id))
    return [
        (npc_id, npc.location_id)
        for npc_id, npc in game_state.npcs.items()
        if npc.location_id is not None
        and npc.location_id in city_ids
        and npc.location_id != event_location_id
        and npc_id not in witness_ids
    ]


def _city_root(locations: dict[UUID, Location], location_id: UUID) -> UUID:
    """Walk up ``parent_location_id`` to the first city, or the topmost node."""
    current = location_id
    visited: set[UUID] = set()
    while current in locations and current not in visited:
        visited.add(current)
        node = locations[current]
        if node.location_type == "city" or node.parent_location_id is None:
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
