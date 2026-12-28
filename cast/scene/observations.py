"""What an observer can perceive without access to the world's private item labels."""

from uuid import UUID

from models.game_state import GameState
from models.inventory import InventoryEntry, PhysicalItem, visible
from models.npc_card import NPCCard


def observations(
    gs: GameState, npc: NPCCard, inspection: str = "", *, include_ordinary: bool = False
) -> dict[UUID, str]:
    scene = gs.current_scene
    if not scene or not any(seat.uuid == npc.uuid for seat in scene.npcs_present):
        return {}
    result: dict[UUID, str] = {}

    def observe(entry: InventoryEntry, source: str) -> None:
        item = entry.item
        if not isinstance(item, PhysicalItem):
            return
        if not item.anachronism:
            if include_ordinary:
                result[entry.uuid] = f"{source}: {entry.observed()}"
            return
        close = inspection.casefold() == entry.name.casefold() or (
            inspection == "player" and source == "player" and item.placement == "worn"
        )
        result[entry.uuid] = f"{source}: {entry.observed(inspect=close)}"

    for entry in visible(gs.player.inventory):
        observe(entry, "player")
    for entry in visible(gs.world_state.ground.get(scene.location_id, []), carried=False):
        observe(entry, "scene")
    for seat in scene.npcs_present:
        if seat.uuid and seat.uuid != npc.uuid and seat.uuid in gs.npcs:
            card = gs.npcs[seat.uuid]
            for entry in visible(card.inventory):
                observe(entry, card.short_descriptor or seat.role)
    return result
