"""Setting, player, location, scene, game-event and world-state ↔ DB row converters.

Column specs are explicit field-name tuples (see :mod:`db.converters._common`);
columns whose name or shape differs from the model are spelled out per converter.
``WorldState`` is one JSONB blob on ``game_states``: Pydantic handles both
directions, and a legacy ``NULL`` payload loads as a fresh empty :class:`WorldState`.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from db.converters._common import entity_kwargs, entity_row, models_to_rows, row_to_model
from models.game_state import PlayerState
from models.location import Location
from models.scene import Scene, SceneNPC
from models.setting import Setting
from models.world_state import WorldState
from timeline.event import EventEffect, GameEvent

_NAME = "name"
_NPCS_PRESENT = "npcs_present"
_POINTS_OF_INTEREST = "points_of_interest"
_LOCATION_ID = ("location_id",)
_SETTING_FIELDS = (
    _NAME,
    "time_period",
    "region",
    "summary",
    "key_persons",
    "key_events",
    "traditions",
    "technologies",
    "social_structure",
)
_PLAYER_FIELDS = (_NAME, "inventory", "appearance", "physical_status", "player_event_log")
_PLAYER_UUID_SETS = ("known_npcs", "learned_facts")
_LOCATION_FIELDS = (_NAME, "description", "location_type", "tags", "object_states")
_LOCATION_LISTS = ("connected_locations", _NPCS_PRESENT, _POINTS_OF_INTEREST)
_PARENT_ID = ("parent_location_id",)
_SCENE_FIELDS = ("description", "ambient_description", "time_of_day", "narrated_text")
_EVENT_FIELDS = (_NAME, "scheduled_at", "duration", "completes_at", "scope", "on_complete_description")
_EVENT_IDS = ("owner_id", *_LOCATION_ID)


def setting_to_row(setting: Setting, game_state_id: str) -> dict[str, Any]:
    return {**entity_row(setting, game_state_id, _SETTING_FIELDS), "locations_data": setting.locations}


def row_to_setting(row) -> Setting:
    return Setting(locations=row["locations_data"], **entity_kwargs(row, _SETTING_FIELDS))


def player_to_row(player: PlayerState, game_state_id: str) -> dict[str, Any]:
    return {
        **entity_row(player, game_state_id, _PLAYER_FIELDS, _LOCATION_ID),
        "known_npcs": sorted(map(str, player.known_npcs)),
        "learned_facts": sorted(map(str, player.learned_facts)),
    }


def row_to_player(row) -> PlayerState:
    return PlayerState(**entity_kwargs(row, (*_PLAYER_FIELDS, *_PLAYER_UUID_SETS), _LOCATION_ID))


def location_to_row(loc: Location, game_state_id: str) -> dict[str, Any]:
    return {
        **entity_row(loc, game_state_id, _LOCATION_FIELDS, _PARENT_ID),
        "connected_locations": list(map(str, loc.connected_locations)),
        _NPCS_PRESENT: list(map(str, loc.npcs_present)),
        _POINTS_OF_INTEREST: models_to_rows(loc.points_of_interest),
    }


def row_to_location(row) -> Location:
    return Location(**entity_kwargs(row, (*_LOCATION_FIELDS, *_LOCATION_LISTS), _PARENT_ID))


def scene_to_row(scene: Scene, game_state_id: str, is_current: bool = False, scene_number: int = 0) -> dict[str, Any]:
    return {
        **entity_row(scene, game_state_id, _SCENE_FIELDS, _LOCATION_ID),
        "is_current": is_current,
        "scene_number": scene_number,
        _NPCS_PRESENT: models_to_rows(scene.npcs_present),
        _POINTS_OF_INTEREST: models_to_rows(scene.points_of_interest),
    }


def _scene_npc(npc_entry: Any) -> SceneNPC:
    if isinstance(npc_entry, dict):
        return SceneNPC.model_validate(npc_entry)
    return SceneNPC(role=npc_entry, uuid=npc_entry)  # legacy row: a bare NPC UUID string


def row_to_scene(row) -> Scene:
    npcs = [_scene_npc(npc_entry) for npc_entry in row[_NPCS_PRESENT]]
    return Scene(npcs_present=npcs, **entity_kwargs(row, (*_SCENE_FIELDS, _POINTS_OF_INTEREST), _LOCATION_ID))


def game_event_to_row(event: GameEvent, game_state_id: str) -> dict[str, Any]:
    return {
        **entity_row(event, game_state_id, _EVENT_FIELDS, _EVENT_IDS),
        "status": event.status.value,
        "effects": [asdict(eff) for eff in event.effects],
    }


def row_to_game_event(row) -> GameEvent:
    effects = [
        EventEffect(
            effect_type=eff["effect_type"],
            target_id=eff["target_id"],
            effect_data=eff.get("effect_data", eff.get("params", {})),
        )
        for eff in row["effects"]
    ]
    kwargs = entity_kwargs(row, (*_EVENT_FIELDS, "status"), _EVENT_IDS)
    return GameEvent(effects=effects, **kwargs)


def world_state_to_dict(state: WorldState) -> dict[str, Any]:
    """Serialise a :class:`WorldState` into a JSON-ready dict."""
    return state.model_dump(mode="json")


def dict_to_world_state(payload: dict[str, Any] | None) -> WorldState:
    """Rehydrate a :class:`WorldState` from a JSONB payload."""
    return row_to_model(WorldState, payload) or WorldState()
