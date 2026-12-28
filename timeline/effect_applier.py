"""EffectApplier — applies resolved event effects to game state."""

from __future__ import annotations

from collections.abc import Callable
from types import MappingProxyType
from typing import TYPE_CHECKING

from loguru import logger

from knowledge.memory_preservation import preserve_departing_npc_memories
from knowledge.node import CanonSource, KnowledgeNode, KnowledgeScope, KnowledgeSource
from models.inventory import remove_item
from models.scene import SceneNPC
from timeline.effect_memory import capture_pre_state, coerce_uuid, emit_memory, find_npc
from timeline.event import EventEffect

if TYPE_CHECKING:
    from knowledge.graph import KnowledgeGraph
    from models.game_state import GameState
    from models.npc_card import NPCCard


def _target_npc(game_state: GameState, effect: EventEffect) -> NPCCard | None:
    """Resolve ``effect_data["npc_id"]`` (falling back to ``target_id`` only when the key is absent)."""
    return find_npc(game_state, effect.effect_data.get("npc_id", effect.target_id))


def _apply_add_item(game_state: GameState, _graph: KnowledgeGraph, effect: EventEffect) -> None:
    npc = _target_npc(game_state, effect)
    item = effect.effect_data.get("item")
    if npc and item:
        npc.add_item_to_inventory(item)


def _apply_remove_item(game_state: GameState, _graph: KnowledgeGraph, effect: EventEffect) -> None:
    npc = _target_npc(game_state, effect)
    item = effect.effect_data.get("item")
    if npc and item:
        remove_item(npc.inventory, item)


def _apply_add_knowledge(_game_state: GameState, graph: KnowledgeGraph, effect: EventEffect) -> None:
    data = effect.effect_data
    text = data.get("content")
    if text:
        graph.add_node(
            KnowledgeNode(
                text=text,
                scope=KnowledgeScope[data.get("scope", "local").upper()],
                source=KnowledgeSource.FACT,
                canon=CanonSource.SESSION,
                tags=data.get("tags", []),
                location_id=coerce_uuid(data.get("location_id")),
            )
        )


def _apply_change_attribute(game_state: GameState, _graph: KnowledgeGraph, effect: EventEffect) -> None:
    npc = find_npc(game_state, effect.target_id)
    attribute = effect.effect_data.get("attribute")
    if npc and attribute:
        npc.update_attribute(attribute, effect.effect_data.get("value", 0))


def _apply_change_status(game_state: GameState, _graph: KnowledgeGraph, effect: EventEffect) -> None:
    npc = _target_npc(game_state, effect)
    status = effect.effect_data.get("status")
    if npc and status:
        npc.physical_status = status


def _apply_object_damage(game_state: GameState, _graph: KnowledgeGraph, effect: EventEffect) -> None:
    data = effect.effect_data
    location_id = coerce_uuid(data.get("location_id") or effect.target_id)
    if location_id is None:
        logger.warning("APPLY_OBJECT_DAMAGE dropped: missing location_id (target_id={0})", effect.target_id)
        return
    location = game_state.locations.get(location_id)
    if location is None:
        logger.warning(
            "APPLY_OBJECT_DAMAGE dropped: unknown location_id={0} (target_id={1})",
            location_id,
            effect.target_id,
        )
        return
    location.record_object_state(data.get("object_key", ""), data.get("state_description", ""))


def _apply_move_npc(game_state: GameState, _graph: KnowledgeGraph, effect: EventEffect) -> None:
    npc = _target_npc(game_state, effect)
    if npc is None:
        return
    if npc.location_id is not None and npc.location_id in game_state.locations:
        game_state.locations[npc.location_id].remove_npc(npc.uuid)
    npc.location_id = coerce_uuid(effect.effect_data.get("to_location_id"))
    if npc.location_id is None:
        return
    if npc.location_id in game_state.locations:
        game_state.locations[npc.location_id].add_npc(npc.uuid)
    scene = game_state.current_scene
    if scene and scene.location_id == npc.location_id and all(snpc.uuid != npc.uuid for snpc in scene.npcs_present):
        scene.npcs_present.append(SceneNPC(role=npc.occupation or npc.name, uuid=npc.uuid))


def _apply_remove_npc(game_state: GameState, graph: KnowledgeGraph, effect: EventEffect) -> None:
    npc = find_npc(game_state, effect.target_id)
    if npc is None:
        return
    if npc.location_id is not None:
        # Preserve BEFORE mutation: afterwards there is no location anchor to find same-city listeners.
        preserve_departing_npc_memories(graph, game_state, npc.uuid, npc.location_id)
        if npc.location_id in game_state.locations:
            game_state.locations[npc.location_id].remove_npc(npc.uuid)
    scene = game_state.current_scene
    if scene:
        scene.npcs_present = [snpc for snpc in scene.npcs_present if snpc.uuid != npc.uuid]
    game_state.npcs.pop(npc.uuid)


_HANDLERS: MappingProxyType[str, Callable[[GameState, KnowledgeGraph, EventEffect], None]] = MappingProxyType(
    {
        "MOVE_NPC": _apply_move_npc,
        "ADD_ITEM": _apply_add_item,
        "REMOVE_ITEM": _apply_remove_item,
        "ADD_KNOWLEDGE": _apply_add_knowledge,
        "CHANGE_ATTRIBUTE": _apply_change_attribute,
        "CHANGE_STATUS": _apply_change_status,
        "APPLY_OBJECT_DAMAGE": _apply_object_damage,
        "REMOVE_NPC": _apply_remove_npc,
    },
)


class EffectApplier:
    """Applies event effects via :data:`_HANDLERS`; unknown types (e.g. Director-owned ``SPAWN_NPC``) are skipped."""

    def __init__(self, game_state: GameState, graph: KnowledgeGraph):
        self._game_state = game_state
        self._graph = graph

    def apply(self, effect: EventEffect) -> None:
        """Apply a single EventEffect, capturing pre-state first for its witness memory."""
        apply_fn = _HANDLERS.get(effect.effect_type.upper())
        if not apply_fn:
            return
        pre = capture_pre_state(self._game_state, effect)
        apply_fn(self._game_state, self._graph, effect)
        if pre:
            emit_memory(self._game_state, self._graph, effect, pre)
