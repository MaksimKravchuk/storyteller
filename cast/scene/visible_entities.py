"""Collect the player-visible entities (NPCs, POIs, tracked items) for a turn.

Single source of truth for the vocabulary :func:`formatting.entity_markup.wrap_entities` links in prose.
"""

from __future__ import annotations

from collections import Counter

from loguru import logger

from cast.schemas.turn_outputs import TurnOutputs
from models.game_state import GameState
from models.inventory import visible
from models.location import Location
from models.scene import Scene
from models.visible_entity import VisibleEntity


def collect_for_turn(raw_outputs: TurnOutputs, game_state: GameState) -> list[VisibleEntity]:
    """Collect for this turn's scene (new or current, so continuation turns keep highlights)."""
    scene = raw_outputs.scene or game_state.current_scene
    if scene is None:
        return []
    return collect_visible_entities(scene, game_state, game_state.locations.get(scene.location_id))


def collect_visible_entities(scene: Scene, game_state: GameState, location: Location | None) -> list[VisibleEntity]:
    """Return every entity addressable by the player."""
    entities = _npc_entities(scene, game_state)
    entities.extend(
        VisibleEntity(kind="poi", id=str(poi.uuid), names=list(poi.names)) for poi in scene.points_of_interest
    )
    entities.extend(
        VisibleEntity(kind="item", id=str(item.uuid), names=[item.name])
        for item in visible(game_state.world_state.ground.get(scene.location_id, []), carried=False)
    )
    if location is not None:
        entities.extend(_item_entities(location, entities))
    return entities


def _npc_entities(scene: Scene, game_state: GameState) -> list[VisibleEntity]:
    """One entity per generated NPC; stubs are skipped, stale uuids are skipped and logged."""
    role_counts = Counter(snpc.role for snpc in scene.npcs_present)
    entities: list[VisibleEntity] = []
    for snpc in scene.npcs_present:
        if snpc.uuid is None:
            continue
        card = game_state.npcs.get(snpc.uuid)
        if card is None:
            logger.warning(
                "visible_entities._npc_entities: scene uuid={0} role={1} missing from game_state.npcs",
                snpc.uuid,
                snpc.role,
            )
            continue
        names = card.known_names_for_player(game_state, snpc.role)
        # The scene role ("городовой у будки") is how the Narrator's scene prose
        # tends to refer to the NPC, so it is matched too. It only steers which
        # words become clickable; the gesture still resolves to the gated label.
        # A role two NPCs share would link both mentions to one of them, so it is skipped.
        if snpc.role and role_counts[snpc.role] == 1 and snpc.role not in names:
            names = [*names, snpc.role]
        entities.append(VisibleEntity(kind="npc", id=str(snpc.uuid), names=names))
    return entities


def _item_entities(location: Location, already_collected: list[VisibleEntity]) -> list[VisibleEntity]:
    """Surface ``location.object_states`` keys not already covered by a POI alias.

    Coverage is token-based, not substring: key ``"ar"`` still surfaces beside alias ``"bar"``.
    """
    covered = {token for entity in already_collected for name in entity.names for token in name.lower().split()}
    return [
        VisibleEntity(kind="item", id=key, names=[key])
        for key in location.object_states
        if not key.strip() or not set(key.lower().split()) <= covered
    ]
