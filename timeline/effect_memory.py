"""Effect-driven witness memory writes for EffectApplier.

When an EventEffect mutates NPC state, co-located NPCs get a memory of it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID

from knowledge.memory_slots import EMPTY_SLOTS, MemoryEvent, MemorySlots, write_event_memory
from knowledge.node import KnowledgeScope
from knowledge.rumor import witnesses_at
from timeline.event import EventEffect

if TYPE_CHECKING:
    from knowledge.graph import KnowledgeGraph
    from models.game_state import GameState
    from models.npc_card import NPCCard


def coerce_uuid(raw: Any) -> UUID | None:
    """Return ``raw`` as a ``UUID``; ``None``/``""`` mean "omitted" and return ``None``.

    Any other unparseable value raises ``ValueError``: it signals corrupted serialized state.
    """
    if raw is None or raw == "":
        return None
    if isinstance(raw, UUID):
        return raw
    return UUID(str(raw))


def find_npc(game_state: GameState, raw_id: Any) -> NPCCard | None:
    """Look up an NPC by a raw payload id."""
    npc_id = coerce_uuid(raw_id)
    return None if npc_id is None else game_state.npcs.get(npc_id)


@dataclass(frozen=True)
class EffectPreState:
    """Target NPC state captured before an effect runs (``MOVE_NPC`` / ``REMOVE_NPC`` destroy it)."""

    npc_id: UUID
    npc_name: str
    location_id: UUID | None


def capture_pre_state(game_state: GameState, effect: EventEffect) -> EffectPreState | None:
    """Snapshot the target NPC before the handler mutates or removes it."""
    npc = find_npc(game_state, effect.effect_data.get("npc_id") or effect.target_id)
    return EffectPreState(npc.uuid, npc.name, npc.location_id) if npc else None


def describe_effect(effect: EventEffect, name: str) -> tuple[str | None, MemorySlots]:
    """Return what witnesses remember about ``name``: the text (``None`` = nothing) and its slots."""
    data = effect.effect_data
    etype = effect.effect_type.upper()
    match etype:
        case "ADD_ITEM" | "REMOVE_ITEM":
            item = data.get("item")
            verb = "acquired" if etype == "ADD_ITEM" else "lost"
            text = f"{name} {verb} {item}" if item else None
            return text, MemorySlots(subject=name, action=verb, object=item or None)
        case "CHANGE_ATTRIBUTE":
            attribute = data.get("attribute")
            text = f"{name}'s {attribute} changed" if attribute else None
            return text, MemorySlots(subject=name, action="changed_attribute", object=attribute or None)
        case "CHANGE_STATUS":
            raw_status = data.get("status", "")
            status = raw_status.strip().lower()
            if status == "dead":
                return f"{name} died", MemorySlots(subject=name, action="died", outcome=status)
            text = f"{name}'s condition changed to {raw_status}" if raw_status else None
            return text, MemorySlots(subject=name, action="changed_status", outcome=status or None)
        case "MOVE_NPC":
            destination = data.get("to_location_id")
            text = f"{name} departed for {destination}" if destination else f"{name} departed"
            return text, MemorySlots(subject=name, action="departed", outcome=destination or None)
        case "REMOVE_NPC":
            return f"{name} is no longer here", MemorySlots(subject=name, action="left_scene")
        case _:
            return None, EMPTY_SLOTS


def emit_memory(game_state: GameState, graph: KnowledgeGraph, effect: EventEffect, pre: EffectPreState) -> None:
    """Emit witness memories for ``effect``, if any.

    LOCAL-scope effects need co-located witnesses; CITY-scope deaths emit the rumor regardless.
    """
    text, slots = describe_effect(effect, pre.npc_name)
    if text is None:
        return
    scope = KnowledgeScope.CITY if slots.action == "died" else KnowledgeScope.LOCAL
    witness_ids = witnesses_at(game_state, pre.location_id, exclude_id=pre.npc_id)
    if not witness_ids and scope == KnowledgeScope.LOCAL:
        return
    write_event_memory(
        graph,
        MemoryEvent(
            event_description=text,
            witness_ids=witness_ids,
            scope=scope,
            location_id=pre.location_id,
            game_time=game_state.game_clock,
            slots=slots,
        ),
    )
