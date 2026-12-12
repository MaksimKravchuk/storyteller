"""Scene-end consolidation of the per-scene action log into long-term memory.

Both phases read only the scene log and call back into MemoryManager; no graph state is touched here.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

from loguru import logger

from knowledge import node as _node, salience as salience_presets
from knowledge.memory_slots import MemorySlots
from models.scene_action_log import SceneActionEntry

if TYPE_CHECKING:
    from knowledge.memory import DialoguePair, MemoryManager

# Caps the description in the phase-2 failure log (the only forensic
# trail for a silently-lost combat / intimidation memory).
_DESC_PREVIEW_CHARS = 120


@dataclass(frozen=True)
class SceneConsolidationRequest:
    """Bundle of inputs for :func:`consolidate_scene`.

    ``player_appearance``, when set, makes player entries render as who the player visibly was
    ("the foreign Slav in dark furs threatened me") instead of "someone".
    """

    entries: list[SceneActionEntry]
    present_npc_uuids: list[UUID]
    game_time: float
    location_id: UUID | None
    player_subject_id: UUID | None
    player_appearance: str | None = None


async def consolidate_scene(manager: MemoryManager, request: SceneConsolidationRequest) -> None:
    """Persist the per-scene action log into long-term memory.

    Phase 1 writes one ``PERSONAL_EXPERIENCE`` summary per present NPC (non-fatal to phase 2);
    phase 2 writes one shared LOCAL node per ``significant`` entry not ``already_persisted`` by
    combat / witness hooks. No-op when the log is empty or no NPC was present.
    """
    if not request.entries or not request.present_npc_uuids:
        return
    await run_summary_phase(manager, request)
    await _significant_phase(manager, request)


async def run_summary_phase(manager: MemoryManager, request: SceneConsolidationRequest) -> None:
    """Run phase 1, swallowing its failure so phase 2 still persists.

    The scene-swap caller wipes the action log right after this returns, so a propagated
    phase-1 error would permanently lose every combat / witness node. ``CancelledError`` propagates.
    """
    try:
        await _summary_phase(manager, request)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception(
            "Scene per-NPC summary phase failed; significant events still persist (entries={}, npcs={}, location={})",
            len(request.entries),
            len(request.present_npc_uuids),
            request.location_id,
        )


async def _summary_phase(manager: MemoryManager, request: SceneConsolidationRequest) -> None:
    """Write one summary memory per NPC, scoped to its presence window.

    The window starts at the turn the NPC first acts or witnesses, so a reply keeps the
    utterance it answered. Under-attributing earlier silent turns is deliberate: it beats
    fabricating first-person memories of events the NPC missed.
    """
    pairs: list[DialoguePair] = []
    for npc_uuid in request.present_npc_uuids:
        start = _presence_start_index(request.entries, npc_uuid)
        if start is None:
            continue
        rendered = _render_log_for_summariser(request.entries[start:], request.player_appearance)
        pairs.append((npc_uuid, rendered))
    if not pairs:
        return
    await manager.summarize_interactions_batch(
        pairs,
        game_time=request.game_time,
        location_id=request.location_id,
        salience=salience_presets.ROUTINE_DIALOGUE,
        subject_id=request.player_subject_id,
    )


def _first_appearance_index(entries: list[SceneActionEntry], npc_uuid: UUID) -> int | None:
    """Index of the first entry where *npc_uuid* acts or is a witness (``witness_ids`` are JSONB strings)."""
    witness_key = str(npc_uuid)
    return next(
        (
            idx
            for idx, entry in enumerate(entries)
            if entry.actor_uuid == npc_uuid or witness_key in entry.metadata.get("witness_ids", ())
        ),
        None,
    )


def _presence_start_index(entries: list[SceneActionEntry], npc_uuid: UUID) -> int | None:
    """Index of the first entry of the turn (same ``game_clock``) *npc_uuid* first appears in."""
    first_idx = _first_appearance_index(entries, npc_uuid)
    if first_idx is None:
        return None
    pivot_clock = entries[first_idx].game_clock
    start = first_idx
    while start > 0 and entries[start - 1].game_clock == pivot_clock:
        start -= 1
    return start


def _render_log_for_summariser(
    entries: list[SceneActionEntry],
    player_appearance: str | None = None,
) -> str:
    """Flatten the scene log into a transcript the summariser prompt can read."""
    from cast.scene_log import render_scene_log_entry_body

    return "\n".join(render_scene_log_entry_body(entry, player_appearance) for entry in entries)


async def _significant_phase(manager: MemoryManager, request: SceneConsolidationRequest) -> None:
    """Phase 2 — write one shared LOCAL node per significant entry."""
    from knowledge.memory import MemoryEvent

    significant = [
        entry for entry in request.entries if entry.significant and not entry.metadata.get("already_persisted")
    ]
    if not significant:
        return
    coros = [
        manager.create_memory_from_event(
            MemoryEvent(
                event_description=entry.description,
                witness_ids=request.present_npc_uuids,
                scope=_node.KnowledgeScope.LOCAL,
                location_id=request.location_id,
                game_time=entry.game_clock,
                salience=_salience_for_entry(entry),
                slots=_slots_for_entry(entry),
                subject_id=entry.actor_uuid,
            ),
        )
        for entry in significant
    ]
    # Best-effort: one failing write must not abort its siblings; the caller clears the log anyway.
    # ``CancelledError`` still propagates.
    write_outcomes = await asyncio.gather(*coros, return_exceptions=True)
    for entry, outcome in zip(significant, write_outcomes):
        if isinstance(outcome, asyncio.CancelledError):
            raise outcome
        if isinstance(outcome, BaseException):
            logger.opt(exception=outcome).error(
                "Significant-event consolidation failed (action={} actor={} target={} location={} clock={} desc={!r})",
                entry.action_type,
                entry.actor_name or "event",
                entry.target_name,
                request.location_id,
                entry.game_clock,
                entry.description[:_DESC_PREVIEW_CHARS],
            )


def _salience_for_entry(entry: SceneActionEntry) -> float:
    """Pick a salience preset for a significant scene-log entry."""
    if entry.action_type == "ATTACK":
        return salience_presets.COMBAT
    if entry.action_type == "INTIMIDATE":
        return salience_presets.RETALIATION
    return salience_presets.OBJECT_INTERACTION


def _slots_for_entry(entry: SceneActionEntry) -> MemorySlots:
    """Derive structured slots for a significant scene-log entry."""
    return MemorySlots(
        subject=entry.actor_name or None,
        object=entry.target_name,
        action=entry.action_type.lower() or None,
    )
