"""Seed a fresh game from researched Setting data.

``populate_graph_from_setting`` turns the setting into FACT knowledge nodes;
``materialise_setting_locations`` turns its location entries into ``Location``
objects and places a player without a location in the first one.
"""

from __future__ import annotations

from typing import Any

from knowledge.graph import KnowledgeGraph
from knowledge.node import CanonSource, KnowledgeNode, KnowledgeScope, KnowledgeSource
from models.game_state import GameState
from models.location import Location
from models.setting import Setting

_KEY_NAME = "name"
_KEY_DESCRIPTION = "description"
_KEY_TYPE = "type"


def _format_person_content(person: dict[str, Any]) -> str:
    name = person.get(_KEY_NAME, "Unknown")
    role = person.get("role", "")
    description = person.get(_KEY_DESCRIPTION, "")
    return f"{name}: {role}. {description}"


def _format_event_content(event: dict[str, Any]) -> str:
    name = event.get(_KEY_NAME, "Unknown event")
    date = event.get("date", "")
    description = event.get(_KEY_DESCRIPTION, "")
    return f"{name} ({date}): {description}"


def _format_location_content(loc: dict[str, Any]) -> str:
    name = loc.get(_KEY_NAME, "Unknown place")
    loc_type = loc.get(_KEY_TYPE, "")
    description = loc.get(_KEY_DESCRIPTION, "")
    return f"{name} ({loc_type}): {description}"


def _add_node(
    graph: KnowledgeGraph,
    node_content: str,
    scope: KnowledgeScope,
    required_education: int = 0,
    tags: list[str] | None = None,
) -> None:
    """Add a FACT knowledge node to the graph."""
    graph.add_node(
        KnowledgeNode(
            text=node_content,
            scope=scope,
            source=KnowledgeSource.FACT,
            canon=CanonSource.HISTORICAL,
            required_education=required_education,
            tags=tags or [],
        )
    )


def _add_persons_and_events(graph: KnowledgeGraph, setting: Setting) -> None:
    """Add key persons and events from setting to knowledge graph."""
    for person in setting.key_persons:
        _add_node(
            graph,
            _format_person_content(person),
            KnowledgeScope.COUNTRY,
            required_education=3,
            tags=["person", "politics"],
        )
    for event in setting.key_events:
        _add_node(
            graph,
            _format_event_content(event),
            KnowledgeScope.REGION,
            required_education=2,
            tags=["event", "history"],
        )


def _add_locations_and_culture(graph: KnowledgeGraph, setting: Setting) -> None:
    """Add locations, traditions, technologies, and social structure."""
    for loc in setting.locations:
        _add_node(
            graph,
            _format_location_content(loc),
            KnowledgeScope.CITY,
            tags=["location"],
        )
    for tradition in setting.traditions:
        _add_node(graph, tradition, KnowledgeScope.REGION, tags=["tradition", "culture"])
    for tech in setting.technologies:
        _add_node(
            graph,
            tech,
            KnowledgeScope.REGION,
            required_education=1,
            tags=["technology"],
        )
    if setting.social_structure:
        _add_node(
            graph,
            setting.social_structure,
            KnowledgeScope.COUNTRY,
            required_education=2,
            tags=["society", "social_structure"],
        )


def populate_graph_from_setting(graph: KnowledgeGraph, setting: Setting) -> None:
    """Convert Setting data into knowledge graph nodes."""
    graph.add_node(
        KnowledgeNode(
            text=setting.summary,
            scope=KnowledgeScope.WORLD,
            source=KnowledgeSource.FACT,
            canon=CanonSource.HISTORICAL,
            tags=["setting", "overview"],
        )
    )
    _add_persons_and_events(graph, setting)
    _add_locations_and_culture(graph, setting)


def materialise_setting_locations(game_state: GameState) -> None:
    """No-op when ``game_state.locations`` already has entries — restored sessions arrive with locations preserved."""
    if game_state.locations:
        return
    for entry in game_state.setting.locations:
        name = (entry.get(_KEY_NAME) or "").strip()
        if not name:
            continue
        loc = Location(
            name=name,
            description=entry.get(_KEY_DESCRIPTION, ""),
            location_type=entry.get(_KEY_TYPE) or "generic",
        )
        game_state.locations[loc.uuid] = loc
        if game_state.player.location_id is None:
            game_state.player.location_id = loc.uuid
