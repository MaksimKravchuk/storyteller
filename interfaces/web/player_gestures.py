"""Resolve a language-neutral player gesture into an action phrase in the session language (ADR-0006/0010).

Targets resolve against **persisted** state (scene NPCs / points of interest, location object states), not
``last_visible_entities``, which is empty after ``resume_session``. NPC names go only through
:meth:`NPCCard.label_for_player`, so a stranger's name never leaks.
"""

from __future__ import annotations

from cast.scene.player_gesture_phrases import get_gesture_phrases
from interfaces.web.errors import PlayerFacingError
from interfaces.web.schemas import PlayerGesture
from interfaces.web.views import build_world_view
from models.game_state import GameState
from models.inventory import visible
from models.scene import Scene


class GestureResolutionError(PlayerFacingError):
    """A gesture's target could not be resolved against current game state (HTTP 422)."""

    status_code = 422
    detail = "That is no longer available to interact with."


def compose_player_gesture(game_state: GameState, language: str, gesture: PlayerGesture) -> str:
    """Resolve ``gesture`` to a localized player action phrase or raise :class:`GestureResolutionError`."""
    resolvers = {
        "npc": _resolve_npc,
        "poi": _resolve_poi,
        "item": _resolve_item,
        "location": _resolve_location,
    }
    name = resolvers[gesture.entity_kind](game_state, gesture.entity_id)
    phrases = get_gesture_phrases(language)
    template = {
        "examine": phrases.examine,
        "talk": phrases.talk,
        "attack": phrases.attack,
        "steal": phrases.steal,
        "move": phrases.move,
    }[gesture.intent]
    return template.format(name)


def _require_scene(game_state: GameState) -> Scene:
    scene = game_state.current_scene
    if scene is None:
        raise GestureResolutionError("no active scene to resolve a gesture against")
    return scene


def _resolve_npc(game_state: GameState, entity_id: str) -> str:
    """Resolve an NPC tap to its player-visible label (name-gated)."""
    scene = _require_scene(game_state)
    for scene_npc in scene.npcs_present:
        if scene_npc.uuid is not None and str(scene_npc.uuid) == entity_id:
            card = game_state.npcs.get(scene_npc.uuid)
            if card is None:
                return scene_npc.role
            return card.label_for_player(game_state, scene_npc.role)
    raise GestureResolutionError(f"npc '{entity_id}' is not in the current scene")


def _resolve_poi(game_state: GameState, entity_id: str) -> str:
    scene = _require_scene(game_state)
    for poi in scene.points_of_interest:
        if str(poi.uuid) == entity_id:
            return poi.primary_name
    raise GestureResolutionError(f"point of interest '{entity_id}' is not in the current scene")


def _resolve_item(game_state: GameState, entity_id: str) -> str:
    scene = _require_scene(game_state)
    for item in visible(game_state.world_state.ground.get(scene.location_id, []), carried=False):
        if str(item.uuid) == entity_id:
            return item.name
    location = game_state.locations.get(scene.location_id)
    if location is not None and entity_id in location.object_states:
        return entity_id
    raise GestureResolutionError(f"item '{entity_id}' is not present at the current location")


def _resolve_location(game_state: GameState, entity_id: str) -> str:
    """Resolve a map place to its name, gated by what the map currently shows."""
    world_map = build_world_view(game_state).map
    nodes = [*world_map.breadcrumb, *world_map.connections]
    if world_map.current is not None:
        nodes.append(world_map.current)
    for node in nodes:
        if node.id == entity_id:
            return node.name
    raise GestureResolutionError(f"location '{entity_id}' is not reachable from the current map")
