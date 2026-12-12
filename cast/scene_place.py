"""Keep places and the people in them stable across scene rebuilds.

Every MOVE / SLEEP rebuilds the scene. Without this module each rebuild
landed on a sentinel location and repopulated the scene from free-text
roles, so an NPC the player had talked to was replaced by a freshly
generated stranger (sometimes with the same name) and their memories
became unreachable. Here the Director pins each scene to a ``Location``,
moves the player there, and seats the NPCs who live or work at that place
before any new NPC is generated. Unrecognised places are registered as new
locations linked both ways to the place the player came from.
"""

from __future__ import annotations

from collections.abc import Iterable
from uuid import UUID

from cast.place_residents import present_residents, seat_residents
from models.game_state import GameState
from models.location import Location
from models.scene import Scene

# Sentinel for a scene the Scene Builder could not match to a known place:
# :func:`resolve_scene_location_id` maps every value that is not a known
# place id — a fresh snake_case key, ``"unknown"`` or empty — to this
# all-zero UUID; the Director then registers a new ``Location`` for it.
UNKNOWN_SCENE_LOCATION = UUID(int=0)

_MAX_KNOWN_PLACES = 20
_PLACE_KEY_LENGTH = 8
_PLACE_DESCRIPTION_MAX = 160
_PLACE_NAME_MAX = 60
_UNNAMED_PLACE = "Unnamed place"
_COARSE_LOCATION_TYPES = frozenset(("city", "district", "region", "country"))


def place_key(location_id: UUID) -> str:
    """Return the short id a location is shown under in LLM prompts."""
    return location_id.hex[:_PLACE_KEY_LENGTH]


def resolve_scene_location_id(raw: str | None, known_ids: Iterable[UUID]) -> UUID:
    """Return the known location *raw* names, or the sentinel for a place not seen before.

    Accepts the short :func:`place_key` form and the full UUID string, both
    case-insensitively.
    """
    key = (raw or "").strip().lower()
    if not key:
        return UNKNOWN_SCENE_LOCATION
    for location_id in known_ids:
        if key in {place_key(location_id), str(location_id)}:
            return location_id
    return UNKNOWN_SCENE_LOCATION


def enter_scene(game_state: GameState, scene: Scene, *, allow_new_place: bool) -> None:
    """Pin *scene* to a ``Location``, move the player there and seat its residents.

    ``allow_new_place`` is True when the player travelled (MOVE) or this is
    the first scene; an unrecognised place then becomes a new ``Location``.
    Otherwise (e.g. SLEEP) an unrecognised place means "still here".
    """
    if scene.location_id not in game_state.locations:
        scene.location_id = place_for_unknown_scene(game_state, scene, allow_new_place)
    connect(game_state, game_state.player.location_id, scene.location_id)
    game_state.player.location_id = scene.location_id
    seat_residents(game_state, scene)


def all_targets_in_scene(targets: list[str], game_state: GameState) -> bool:
    """Return True when every target names (or roles) an NPC in the current scene.

    Only then is a MOVE "walk over to them" rather than travel: an NPC the
    player knows from elsewhere ("back to Eira at the landing") is not here.
    """
    scene = game_state.current_scene
    if scene is None:
        return False
    here: set[str] = set()
    for snpc in scene.npcs_present:
        here.add(snpc.role.lower())
        npc = game_state.npcs.get(snpc.uuid) if snpc.uuid else None
        if npc is not None:
            here.update((npc.name.lower(), npc.occupation.lower()))
    return all(target.lower() in here for target in targets)


def format_known_places(game_state: GameState) -> str:
    """Render the Scene Builder's list of known places with the people there now."""
    current = game_state.player.location_id
    place_ids = list(game_state.locations)[-_MAX_KNOWN_PLACES:]
    if current in game_state.locations and current not in place_ids:
        place_ids.insert(0, current)
    return "\n".join(_known_place_line(game_state, location_id, current) for location_id in place_ids)


def _known_place_line(game_state: GameState, location_id: UUID, current: UUID | None) -> str:
    location = game_state.locations[location_id]
    line = "- id {0}: {1}".format(place_key(location_id), location.name)
    if location_id == current:
        line = "{0} (the player is here now)".format(line)
    residents = present_residents(game_state, location_id)
    people = [npc.label_for_player(game_state, npc.occupation) for npc in residents]
    if people:
        line = "{0} | people here now: {1}".format(line, "; ".join(people))
    return line


def place_for_unknown_scene(game_state: GameState, scene: Scene, allow_new_place: bool) -> UUID:
    """Return the location for a scene the Scene Builder could not match to a known place.

    On a non-travel rebuild the player is still where they were; otherwise
    (or when the player has no place yet) the scene becomes a new ``Location``.
    """
    origin_id = game_state.player.location_id
    origin = game_state.locations.get(origin_id) if origin_id else None
    if origin is not None and not allow_new_place:
        return origin.uuid
    location = Location(
        name=_place_name(scene),
        description=scene.description[:_PLACE_DESCRIPTION_MAX],
        parent_location_id=_parent_for(origin),
    )
    game_state.locations[location.uuid] = location
    return location.uuid


def connect(game_state: GameState, origin_id: UUID | None, destination_id: UUID) -> None:
    """Link two distinct known places both ways (idempotent)."""
    locations = game_state.locations
    origin = locations.get(origin_id) if origin_id else None
    destination = locations.get(destination_id)
    if origin is None or destination is None or origin is destination:
        return
    _link(origin, destination.uuid)
    _link(destination, origin.uuid)


def _place_name(scene: Scene) -> str:
    first_sentence = scene.description.split(".")[0]
    return scene.place_name.strip() or first_sentence[:_PLACE_NAME_MAX].strip() or _UNNAMED_PLACE


def _parent_for(origin: Location | None) -> UUID | None:
    """A new place sits inside the origin when it is an area, else beside it."""
    if origin is None:
        return None
    if origin.location_type in _COARSE_LOCATION_TYPES:
        return origin.uuid
    return origin.parent_location_id


def _link(location: Location, other_id: UUID) -> None:
    if other_id not in location.connected_locations:
        location.connected_locations.append(other_id)
