from __future__ import annotations

from uuid import UUID

from pydantic import Field

from models.base_model import StorytellerBase
from models.inventory import Inventory, Item, Money, add_item, remove_item
from models.relationship import Relationship


class Character(StorytellerBase):
    """Base character model; the NPC generator fills the optional appearance / personality fields."""

    name: str
    biography: str = ""
    relationships: list[Relationship] = Field(default_factory=list)
    attributes: dict[str, int] = {}
    inventory: Inventory = []
    appearance: str = ""
    short_descriptor: str = ""
    personality_traits: list[str] = []
    occupation: str = ""
    speech_style: str = ""
    knowledge_scope: str = "local"
    location_id: UUID | None = None

    def update_attribute(self, attribute: str, attribute_value: int) -> None:
        self.attributes[attribute] = attribute_value

    def get_attribute(self, attribute: str, default: int = 0) -> int:
        return self.attributes.get(attribute, default)

    def add_item_to_inventory(self, inventory_item: Item | str) -> None:
        add_item(self.inventory, inventory_item, self.uuid)

    def remove_item_from_inventory(self, inventory_item: str | Money) -> None:
        if not remove_item(self.inventory, inventory_item):
            raise ValueError(f"Item '{inventory_item}' not found in inventory.")
