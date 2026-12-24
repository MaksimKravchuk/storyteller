"""Seed a fresh game from researched Setting data.

``populate_graph_from_setting`` turns the setting into FACT knowledge nodes;
``materialise_setting_locations`` turns its location entries into ``Location``
objects and places a player without a location in the first one.
"""

from __future__ import annotations

from knowledge.graph import KnowledgeGraph
from knowledge.node import CanonSource, KnowledgeNode, KnowledgeScope, KnowledgeSource
from models.game_state import GameState
from models.location import Location
from models.setting import Setting


def populate_graph_from_setting(graph: KnowledgeGraph, setting: Setting) -> None:
    """Convert Setting data into knowledge graph nodes."""

    def add(text: str, scope: KnowledgeScope, tags: list[str], required_education: int = 0) -> None:
        graph.add_node(
            KnowledgeNode(
                text=text,
                scope=scope,
                source=KnowledgeSource.FACT,
                canon=CanonSource.HISTORICAL,
                required_education=required_education,
                tags=tags,
            )
        )

    add(setting.summary, KnowledgeScope.WORLD, ["setting", "overview"])
    for person in setting.key_persons:
        text = f"{person.get('name', 'Unknown')}: {person.get('role', '')}. {person.get('description', '')}"
        add(text, KnowledgeScope.COUNTRY, ["person", "politics"], required_education=3)
    for event in setting.key_events:
        text = f"{event.get('name', 'Unknown event')} ({event.get('date', '')}): {event.get('description', '')}"
        add(text, KnowledgeScope.REGION, ["event", "history"], required_education=2)
    for place in setting.locations:
        text = f"{place.get('name', 'Unknown place')} ({place.get('type', '')}): {place.get('description', '')}"
        add(text, KnowledgeScope.CITY, ["location"])
    for tradition in setting.traditions:
        add(tradition, KnowledgeScope.REGION, ["tradition", "culture"])
    for technology in setting.technologies:
        add(technology, KnowledgeScope.REGION, ["technology"], required_education=1)
    if setting.social_structure:
        add(setting.social_structure, KnowledgeScope.COUNTRY, ["society", "social_structure"], required_education=2)


def materialise_setting_locations(game_state: GameState) -> None:
    """No-op when ``game_state.locations`` already has entries — restored sessions arrive with locations preserved."""
    if game_state.locations:
        return
    for entry in game_state.setting.locations:
        name = (entry.get("name") or "").strip()
        if not name:
            continue
        loc = Location(
            name=name,
            description=entry.get("description", ""),
            location_type=entry.get("type") or "generic",
        )
        game_state.locations[loc.uuid] = loc
        if game_state.player.location_id is None:
            game_state.player.location_id = loc.uuid
