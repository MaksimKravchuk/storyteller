"""Effect-driven witness memory writes for EffectApplier.

When an EventEffect mutates NPC state (inventory, status, location,
...), this module emits graph memories so that co-located NPCs can
later recall the event via ``KnowledgeQueryEngine.get_memories_held_by``.

Also hosts :func:`coerce_uuid`, the single narrowing point for uuid fields in
JSON-roundtripped ``EventEffect.effect_data`` payloads, and the per-effect
memory table (``_SPEC_BY_ETYPE``) that drives both the witness text and the
structured slots (:func:`slots_for_effect`).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any
from uuid import UUID

from knowledge.memory_slots import EMPTY_SLOTS, MemoryEvent, MemorySlots, write_event_memory
from knowledge.node import KnowledgeScope
from knowledge.rumor import witnesses_at
from timeline.event import EventEffect

if TYPE_CHECKING:
    from knowledge.graph import KnowledgeGraph
    from models.game_state import GameState


def coerce_uuid(raw: Any) -> UUID | None:
    """Return ``raw`` as a ``UUID`` (or ``None`` for missing/empty input).

    Asymmetric on purpose: ``None`` and ``""`` are "field omitted" (the
    common case for optional ``effect_data`` keys) and flow through as
    ``None``. Any other non-empty unparseable input raises
    ``ValueError`` from :class:`uuid.UUID` — that signals serialized
    state corruption and should fail loudly rather than silently
    collapse to ``None``.
    """
    if raw is None or raw == "":
        return None
    if isinstance(raw, UUID):
        return raw
    return UUID(str(raw))


_ETYPE_CHANGE_STATUS = "CHANGE_STATUS"
_DATA_STATUS = "status"
_STATUS_DEAD = "dead"


@dataclass(frozen=True)
class _EffectSpec:
    """How one effect type becomes a witness memory.

    ``data_key`` names the ``effect_data`` value carried in the ``slot``
    field and interpolated into ``text``; when it is missing the memory
    falls back to ``bare_text`` (``None`` = no memory at all). ``CHANGE_STATUS``
    is the one special case: its slot carries the stripped/lowercased status,
    and a ``"dead"`` status becomes ``"{name} died"`` at CITY scope.
    """

    action: str
    text: str = ""
    data_key: str | None = None
    slot: str = "object"
    bare_text: str | None = None


_SPEC_BY_ETYPE: MappingProxyType[str, _EffectSpec] = MappingProxyType(
    {
        "ADD_ITEM": _EffectSpec("acquired", "{0} acquired {1}", data_key="item"),
        "REMOVE_ITEM": _EffectSpec("lost", "{0} lost {1}", data_key="item"),
        "CHANGE_ATTRIBUTE": _EffectSpec("changed_attribute", "{0}'s {1} changed", data_key="attribute"),
        _ETYPE_CHANGE_STATUS: _EffectSpec(
            "changed_status",
            "{0}'s condition changed to {1}",
            data_key=_DATA_STATUS,
            slot="outcome",
        ),
        "MOVE_NPC": _EffectSpec(
            "departed",
            "{0} departed for {1}",
            data_key="to_location_id",
            slot="outcome",
            bare_text="{0} departed",
        ),
        "REMOVE_NPC": _EffectSpec("left_scene", bare_text="{0} is no longer here"),
    },
)


def _status(edata: dict) -> str:
    return edata.get(_DATA_STATUS, "").strip().lower()


def _is_death(etype: str, edata: dict) -> bool:
    return etype == _ETYPE_CHANGE_STATUS and _status(edata) == _STATUS_DEAD


def _action(spec: _EffectSpec, etype: str, edata: dict) -> str:
    return "died" if _is_death(etype, edata) else spec.action


def slots_for_effect(effect: EventEffect, name: str) -> MemorySlots:
    """Derive structured slots from one ``EventEffect``.

    Returns :data:`~knowledge.memory_slots.EMPTY_SLOTS` for effect types
    we have no slot mapping for; the free-text summary on the
    ``KnowledgeNode`` remains the primary surface either way.
    """
    etype = effect.effect_type.upper()
    spec = _SPEC_BY_ETYPE.get(etype)
    if spec is None:
        return EMPTY_SLOTS
    edata = effect.effect_data
    slot_value = _status(edata) if etype == _ETYPE_CHANGE_STATUS else edata.get(spec.data_key)
    slots = MemorySlots(subject=name, action=_action(spec, etype, edata))
    return replace(slots, **{spec.slot: slot_value or None})


@dataclass(frozen=True)
class EffectPreState:
    """Target NPC state captured before an effect runs.

    ``MOVE_NPC`` mutates ``location_id`` and ``REMOVE_NPC`` pops the NPC
    from game state; without this pre-capture, the memory emitter would
    have no way to resolve the original departure location or name when
    composing witness text after the handler finishes.
    """

    npc_id: UUID | None = None
    npc_name: str = ""
    location_id: UUID | None = None


def capture_pre_state(game_state: GameState, effect: EventEffect) -> EffectPreState:
    """Snapshot the target NPC before the handler mutates or removes it."""
    npc_id = coerce_uuid(effect.effect_data.get("npc_id") or effect.target_id)
    if npc_id is None:
        return EffectPreState()
    npc = game_state.npcs.get(npc_id)
    if npc is None:
        return EffectPreState()
    return EffectPreState(npc_id=npc_id, npc_name=npc.name, location_id=npc.location_id)


def _plan_text(effect: EventEffect, name: str) -> str | None:
    etype = effect.effect_type.upper()
    spec = _SPEC_BY_ETYPE.get(etype)
    if spec is None:
        return None
    if _is_death(etype, effect.effect_data):
        return "{0} died".format(name)
    data_value = effect.effect_data.get(spec.data_key)
    if data_value:
        return spec.text.format(name, data_value)
    return spec.bare_text.format(name) if spec.bare_text else None


def emit_memory(
    game_state: GameState,
    graph: KnowledgeGraph,
    effect: EventEffect,
    pre: EffectPreState,
) -> None:
    """Emit witness memories for ``effect``, if any.

    Silent when the target NPC was missing (empty pre-state), when the
    effect type has no ``_SPEC_BY_ETYPE`` row (``ADD_KNOWLEDGE``, ``SPAWN_NPC``,
    unknown), or when a LOCAL-scope effect finds no co-located
    witnesses. CITY-scope effects still emit the wider rumor even
    without witnesses.
    """
    if pre.npc_id is None:
        return
    text = _plan_text(effect, pre.npc_name)
    if text is None:
        return
    is_death = _is_death(effect.effect_type.upper(), effect.effect_data)
    scope = KnowledgeScope.CITY if is_death else KnowledgeScope.LOCAL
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
            slots=slots_for_effect(effect, pre.npc_name),
        ),
    )
