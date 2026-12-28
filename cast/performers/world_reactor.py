"""World Reactor — resolves a player's physical action against a scene object."""

from __future__ import annotations

from typing import Any

from cast.npc.common import initialised_scene_witnesses
from cast.performers.base import BasePerformer
from cast.schemas.world_effect import WorldEffect
from llm.base_client import BaseLLMClient
from models.game_state import GameState
from models.inventory import Inventory, PhysicalItem, visible
from prompts.world_reactor_prompts import get_world_reactor_prompts

_SETTING_SUMMARY_MAX = 1500
_SCENE_DESC_PREVIEW = 200


def scene_hint(game_state: GameState) -> str:
    """Return the short scene-description preview fed into object prompts."""
    scene = game_state.current_scene
    return scene.description[:_SCENE_DESC_PREVIEW] if scene else "unknown location"


def _contents(bag: Inventory) -> str:
    lines: list[str] = []
    for entry in bag:
        text = f"[{entry.uuid}] {entry.summary}"
        if isinstance(entry.item, PhysicalItem) and entry.item.container == "open" and entry.contents:
            text += f" [inside: {_contents(entry.contents)}]"
        lines.append(text)
    return ", ".join(lines) or "-"


def _inventory(gs: GameState) -> str:
    lines = [_contents(gs.player.inventory)]
    if gs.current_scene:
        lines.append("ground: " + _contents(gs.world_state.ground.get(gs.current_scene.location_id, [])))
        for uid in initialised_scene_witnesses(gs):
            npc = gs.npcs[uid]
            carried = ", ".join(f"[{entry.uuid}] {entry.observed()}" for entry in visible(npc.inventory))
            lines.append(f"{npc.name} [{uid}]: {carried or '-'}")
    return "\n".join(lines)


class WorldReactor(BasePerformer):
    """Returns a :class:`WorldEffect`: strictly physical outcome, persistent delta, inventory and delayed events."""

    def __init__(self, *, llm_client: BaseLLMClient, language: str = "English"):
        prompts = get_world_reactor_prompts(language)
        super().__init__(llm_client=llm_client, system_prompt_template=prompts.system)
        self._react_template = prompts.react
        self.set_context(language=language)

    async def act(self, input_data: str, context: dict[str, Any]) -> WorldEffect:
        """Resolve ``player_action`` against the object named ``input_data``; ``context`` needs ``game_state``."""
        game_state: GameState = context["game_state"]
        self.set_context(setting_summary=game_state.setting.summary[:_SETTING_SUMMARY_MAX])
        prompt = self._react_template.format(
            player_action=context.get("player_action", ""),
            object_name=input_data,
            context_hint=scene_hint(game_state),
            player_inventory=_inventory(game_state),
        )
        return await self._send_json(prompt, response_model=WorldEffect)
