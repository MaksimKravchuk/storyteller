"""Setting, player, location, scene, game-event and world-state ↔ DB row converters.

Columns whose name or shape differs from the model are spelled out per converter; the rest
map through field-name tuples (see :mod:`db.converters._common`). ``WorldState`` is one JSONB
blob on ``game_states``; a legacy ``NULL`` payload loads as an empty :class:`WorldState`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from db.converters._common import entity_kwargs, entity_row, models_to_rows, row_to_model
from models.game_state import PlayerState
from models.location import Location
from models.scene import Scene, SceneNPC
from models.setting import Setting
from models.world_state import WorldState
from timeline.event import EventEffect, GameEvent

_SETTING_FIELDS = (
    "name",
    "time_period",
    "region",
    "summary",
    "key_persons",
    "key_events",
    "traditions",
    "technologies",
    "social_structure",
)
_PLAYER_FIELDS = ("name", "appearance", "physical_status", "player_event_log")
_LOCATION_FIELDS = ("name", "description", "location_type", "tags", "object_states")
_SCENE_FIELDS = ("description", "ambient_description", "time_of_day", "narrated_text")
_EVENT_FIELDS = ("name", "scheduled_at", "duration", "completes_at", "scope", "on_complete_description")
_EVENT_IDS = ("owner_id", "location_id")


def setting_to_row(setting: Setting, game_state_id: str) -> dict[str, Any]:
    return {**entity_row(setting, game_state_id, _SETTING_FIELDS), "locations_data": setting.locations}


def row_to_setting(row: Mapping[str, Any]) -> Setting:
    return Setting(locations=row["locations_data"], **entity_kwargs(row, _SETTING_FIELDS))


def player_to_row(player: PlayerState, game_state_id: str) -> dict[str, Any]:
    return {
        **entity_row(player, game_state_id, _PLAYER_FIELDS, ("location_id",)),
        "inventory": models_to_rows(player.inventory),
        "known_npcs": sorted(map(str, player.known_npcs)),
        "learned_facts": sorted(map(str, player.learned_facts)),
    }


def row_to_player(row: Mapping[str, Any]) -> PlayerState:
    return PlayerState(
        **entity_kwargs(row, (*_PLAYER_FIELDS, "inventory", "location_id", "known_npcs", "learned_facts"))
    )


def location_to_row(loc: Location, game_state_id: str) -> dict[str, Any]:
    return {
        **entity_row(loc, game_state_id, _LOCATION_FIELDS, ("parent_location_id",)),
        "connected_locations": list(map(str, loc.connected_locations)),
        "npcs_present": list(map(str, loc.npcs_present)),
        "points_of_interest": models_to_rows(loc.points_of_interest),
    }


def row_to_location(row: Mapping[str, Any]) -> Location:
    reshaped = ("parent_location_id", "connected_locations", "npcs_present", "points_of_interest")
    return Location(**entity_kwargs(row, (*_LOCATION_FIELDS, *reshaped)))


def scene_to_row(scene: Scene, game_state_id: str, is_current: bool = False, scene_number: int = 0) -> dict[str, Any]:
    return {
        **entity_row(scene, game_state_id, _SCENE_FIELDS, ("location_id",)),
        "is_current": is_current,
        "scene_number": scene_number,
        "npcs_present": models_to_rows(scene.npcs_present),
        "points_of_interest": models_to_rows(scene.points_of_interest),
    }


def _scene_npc(npc_entry: Any) -> SceneNPC:
    if isinstance(npc_entry, dict):
        return SceneNPC.model_validate(npc_entry)
    return SceneNPC(role=npc_entry, uuid=npc_entry)  # legacy row: a bare NPC UUID string


def row_to_scene(row: Mapping[str, Any]) -> Scene:
    npcs = [_scene_npc(npc_entry) for npc_entry in row["npcs_present"]]
    return Scene(npcs_present=npcs, **entity_kwargs(row, (*_SCENE_FIELDS, "location_id", "points_of_interest")))


def game_event_to_row(event: GameEvent, game_state_id: str) -> dict[str, Any]:
    return {
        **entity_row(event, game_state_id, _EVENT_FIELDS, _EVENT_IDS),
        "status": event.status.value,
        "effects": [asdict(eff) for eff in event.effects],
    }


def row_to_game_event(row: Mapping[str, Any]) -> GameEvent:
    effects = [
        EventEffect(
            effect_type=eff["effect_type"],
            target_id=eff["target_id"],
            effect_data=eff.get("effect_data", eff.get("params", {})),
        )
        for eff in row["effects"]
    ]
    return GameEvent(effects=effects, **entity_kwargs(row, (*_EVENT_FIELDS, *_EVENT_IDS, "status")))


def world_state_to_dict(state: WorldState) -> dict[str, Any]:
    return state.model_dump(mode="json")


def dict_to_world_state(payload: dict[str, Any] | None) -> WorldState:
    return row_to_model(WorldState, payload) or WorldState()
