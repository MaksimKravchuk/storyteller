"""Item Generator — creates precise physical descriptions of items."""

from __future__ import annotations

from typing import Any

from cast.performers.base import BasePerformer
from cast.schemas.responses import ItemExamineResponse, ItemListResponse
from llm.base_client import BaseLLMClient
from llm.turn_event_logger import record_turn_event
from prompts.item_generator_prompts import get_item_generator_prompts

_SETTING_SUMMARY_MAX = 1500


class ItemGenerator(BasePerformer):
    """Produces strict, precise item descriptions — no literary flourishes."""

    def __init__(self, *, llm_client: BaseLLMClient, language: str = "English"):
        prompts = get_item_generator_prompts(language)
        super().__init__(llm_client=llm_client, system_prompt_template=prompts.system)
        self._batch_template = prompts.batch
        self._examine_template = prompts.examine
        self.set_context(language=language)

    async def act(self, input_data: Any, context: dict[str, Any]) -> Any:
        """Dispatch on ``context["mode"]``; ``context`` always needs ``game_state``.

        - ``"batch"``: expand a list of bare item names (uses ``owner_context``).
        - ``"examine"``: describe one item (uses ``context_hint``).

        Physical INTERACTs belong to :class:`cast.performers.world_reactor.WorldReactor`.
        """
        self.set_context(setting_summary=context["game_state"].setting.summary[:_SETTING_SUMMARY_MAX])
        if context.get("mode", "batch") == "examine":
            return await self._examine_item(input_data, context.get("context_hint", ""))
        return await self._expand_inventory(input_data, context.get("owner_context", ""))

    async def _expand_inventory(self, inventory: list[str], owner_context: str) -> list[str]:
        """Expand bare item names into precise descriptions; keep the bare ones when the counts do not match."""
        if not inventory:
            return inventory
        prompt = self._batch_template.format(
            owner_context=owner_context,
            item_list="\n".join(f"- {entry}" for entry in inventory),
        )
        expanded = (await self._send_json(prompt, response_model=ItemListResponse)).expanded
        record_turn_event(
            "item_list",
            {"owner_context": owner_context, "requested": list(inventory), "expanded": list(expanded)},
        )
        return expanded if len(expanded) == len(inventory) else inventory

    async def _examine_item(self, item_name: str, context_hint: str) -> str:
        """Generate a detailed physical examination of a single item."""
        prompt = self._examine_template.format(item_name=item_name, context_hint=context_hint)
        response = await self._send_json(prompt, response_model=ItemExamineResponse)
        record_turn_event(
            "item_examine",
            {"item_name": item_name, "context_hint": context_hint, "description": response.description},
        )
        return response.description or item_name
