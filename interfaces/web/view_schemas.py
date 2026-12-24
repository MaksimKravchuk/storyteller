"""Pydantic models for the read-only views the web API projects out of game state.

``CharacterInfo`` is the player's own state (inventory, known NPCs, learned facts) for the
Character sidebar; ``WorldView`` is the *world around* the player (a connected-locations map,
the people present in the scene, the game clock) for the Map and People & Time panels; the
library models (``Playbill``, ``GameSummary``, ``GameListResponse``) describe the player's
story library. Builders live in ``views.py`` and ``playbill.py``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from interfaces.web.eras import Backdrop

FactSource = Literal["FACT", "RUMOR", "PERSONAL_EXPERIENCE", "HEARSAY"]


class KnownNPC(BaseModel):
    """An NPC the player has been introduced to."""

    name: str
    occupation: str
    descriptor: str


class RememberedFact(BaseModel):
    """A fact the player has personally learned.

    ``source`` is the ``KnowledgeSource`` enum name so the client can
    badge entries without reading the runtime enum module.
    """

    text: str
    source: FactSource


class CharacterInfo(BaseModel):
    """The player-facing Character sidebar payload."""

    name: str
    appearance: str
    physical_status: str
    inventory: list[str]
    known_npcs: list[KnownNPC]
    recent_events: list[str]
    learned_facts: list[RememberedFact]


class LocationNode(BaseModel):
    """A single place rendered as a node on the map.

    ``id`` is ``str(uuid)`` — an opaque token the client never parses;
    ``location_type`` is already normalised to a fixed slug set by the
    ``Location`` model, so the client can style it without a wire-projection map.
    """

    id: str
    name: str
    location_type: str


class MapView(BaseModel):
    """The player's "mental map": where they are and where they can go.

    ``current`` is ``None`` when the player has no resolved location yet.
    ``connections`` are the directly reachable/known neighbours (sorted by
    name). ``breadcrumb`` is the ancestor chain (outermost first, e.g.
    Rome → Forum), excluding ``current`` itself.
    """

    current: LocationNode | None
    connections: list[LocationNode]
    breadcrumb: list[LocationNode]


class ScenePerson(BaseModel):
    """An NPC present in the current scene.

    ``label`` is already name-gated by ``NPCCard.label_for_player`` (the NPC's
    name once introduced, otherwise a descriptor or the scene role). ``known``
    tells the client whether the player has been introduced, so strangers can
    be styled differently.
    """

    label: str
    role: str
    known: bool


class WorldClock(BaseModel):
    """The current game time, derived from the continuous ``game_clock``."""

    day: int
    time_of_day: str
    hour: int


class WorldView(BaseModel):
    """The dashboard payload for the Map and People & Time panels."""

    map: MapView
    people: list[ScenePerson]
    clock: WorldClock
    backdrop: Backdrop | None = None


class PlaybillCastMember(BaseModel):
    """One name on the playbill, already name-gated like ``ScenePerson.label``."""

    label: str
    known: bool


class Playbill(BaseModel):
    """The story's poster copy, captured deterministically after the prologue.

    ``tagline`` is the opening's first sentence; ``cast`` comes from the
    scene's people (``NPCCard.label_for_player``); ``place_type`` and
    ``daypart`` reuse the backend slugs the client already draws as icons.
    ``hero`` is None for an unnamed player; ``hero_look`` feeds the optional
    illustration prompt.
    """

    tagline: str
    setting: str
    hero: str | None
    hero_look: str
    era: str
    region: str
    place: str | None
    place_type: str
    daypart: str
    cast: list[PlaybillCastMember]


class GameSummary(BaseModel):
    """Compact library row for one caller-owned story."""

    game_id: str
    title: str
    setting: str
    turn_count: int
    playbill: Playbill | None = None
    has_poster_image: bool = False


class GameListResponse(BaseModel):
    """Response body for ``GET /api/games``."""

    games: list[GameSummary]
