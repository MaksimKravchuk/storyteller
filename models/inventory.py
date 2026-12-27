"""A physical item lives in exactly one inventory. Its UUID and owner survive moves."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, TypeAdapter

from models.base_model import StorytellerBase

Label = Annotated[str, Field(min_length=1)]
Detail = Annotated[str, Field(max_length=240)]
Placement = Literal["worn", "held", "attached", "stored", "concealed"]


class Anachronism(BaseModel):
    """Setting-relative evidence only. Never include a modern label or explanation."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    visible: Label = Field(max_length=240, description="What a local can see at a glance.")
    inspection: Detail = Field(default="", description="Additional detail visible only up close.")


class PhysicalItem(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: Label
    description: Detail = ""
    placement: Placement = "stored"
    container: Literal["open", "closed", "locked"] | None = None
    anachronism: Anachronism | None = Field(
        default=None, description="Null for ordinary items, sensory clues for anachronisms."
    )


class Belonging(PhysicalItem):
    category: Literal["item", "clothing", "document", "consumable"]
    quantity: int = Field(default=1, gt=0, strict=True)


class Weapon(PhysicalItem):
    category: Literal["weapon"]
    weapon_class: Label
    appearance: Detail = ""
    characteristics: list[Detail] = Field(default_factory=list, max_length=8, description="Observable physical traits.")


class Money(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    category: Literal["money"]
    currency: Label
    amount: int = Field(strict=True, gt=0, description="Whole units of this denomination.")


def _legacy_item(value: Any) -> Any:
    if isinstance(value, str):
        return {"category": "item", "name": value}
    return value


Item = Annotated[Belonging | Weapon | Money, BeforeValidator(_legacy_item)]
_ITEM: TypeAdapter[Item] = TypeAdapter(Item)


class InventoryEntry(StorytellerBase):
    item: Item
    owner_id: UUID | None = None
    contents: list[InventoryEntry] = []

    @property
    def name(self) -> str:
        return self.item.currency if isinstance(self.item, Money) else self.item.name

    @property
    def summary(self) -> str:
        item = self.item
        if isinstance(item, Money):
            return f"{item.amount} {item.currency}"
        details = [item.description]
        if isinstance(item, Weapon):
            details = [item.weapon_class, item.description, item.appearance, *item.characteristics]
        elif item.quantity > 1:
            details.append(f"×{item.quantity}")
        if item.placement != "stored":
            details.append(item.placement)
        if item.container:
            details.append(item.container)
        text = ", ".join(filter(None, details))
        return f"{item.name} ({text})" if text else item.name

    def observed(self, *, inspect: bool = False) -> str:
        if isinstance(self.item, Money) or not self.item.anachronism:
            return self.summary
        evidence = self.item.anachronism
        if inspect and evidence.inspection:
            return f"{evidence.visible} — {evidence.inspection}"
        return evidence.visible


def add_item(bag: list[InventoryEntry], item: Item | str, owner_id: UUID | None = None) -> None:
    data = _ITEM.validate_python(item)
    if isinstance(data, Money):
        for entry in bag:
            coins = entry.item
            if (
                isinstance(coins, Money)
                and coins.currency.casefold() == data.currency.casefold()
                and entry.owner_id == owner_id
            ):
                coins.amount += data.amount
                return
    bag.append(InventoryEntry(item=data.model_copy(deep=True), owner_id=owner_id))


def remove_item(bag: list[InventoryEntry], target: str | Money) -> bool:
    """Debit money or consume a single object. Legacy names must be unambiguous."""
    if isinstance(target, Money):
        balances = [
            (parent, entry, entry.item)
            for parent, entry in accessible(bag)
            if isinstance(entry.item, Money) and entry.item.currency.casefold() == target.currency.casefold()
        ]
        remaining = target.amount
        if sum(coins.amount for _, _, coins in balances) < remaining:
            return False
        for parent, entry, coins in balances:
            if remaining < coins.amount:
                coins.amount -= remaining
                break
            remaining -= coins.amount
            parent.remove(entry)
            if not remaining:
                break
        return True
    key = target.strip().casefold()
    matches = [
        (parent, e)
        for parent, e in accessible(bag)
        if not isinstance(e.item, Money) and (str(e.uuid) == key or e.name.casefold() == key)
    ]
    if len(matches) != 1 or matches[0][1].contents:
        return False
    parent, entry = matches[0]
    if isinstance(entry.item, Belonging) and entry.item.quantity > 1:
        entry.item.quantity -= 1
    else:
        parent.remove(entry)
    return True


def inventory_entries(values: Iterable[Any], owner_id: UUID | None = None) -> list[InventoryEntry]:
    """Read persisted entries or issue fresh IDs for new items and legacy text saves."""
    entries: list[InventoryEntry] = []
    for value in values:
        if isinstance(value, InventoryEntry):
            entries.append(value)
        elif isinstance(value, dict) and "item" in value:
            entries.append(InventoryEntry.model_validate(value))
        else:
            add_item(entries, _ITEM.validate_python(value), owner_id)
    return entries


def _read_inventory(values: list[Any] | None) -> list[InventoryEntry]:
    if not isinstance(values, list):
        raise ValueError("Expected an inventory list")
    return inventory_entries(values)


Inventory = Annotated[list[InventoryEntry], BeforeValidator(_read_inventory)]


def accessible(bag: Inventory) -> Iterator[tuple[Inventory, InventoryEntry]]:
    """Only an unbroken chain of open containers grants physical access."""
    for entry in bag:
        yield bag, entry
        if isinstance(entry.item, PhysicalItem) and entry.item.container == "open":
            yield from accessible(entry.contents)


def visible(bag: Inventory, *, carried: bool = True) -> Iterator[InventoryEntry]:
    for entry in bag:
        item = entry.item
        if isinstance(item, Money):
            if not carried:
                yield entry
            continue
        if item.placement == "concealed" or (carried and item.placement == "stored"):
            continue
        yield entry
        if item.container == "open":
            yield from visible(entry.contents, carried=False)
