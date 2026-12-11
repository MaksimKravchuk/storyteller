"""Scene-end consolidation of the per-scene action log.

Lives outside :mod:`knowledge.memory` so the latter does not exceed
the project's per-module method/member budget. The two phases below
read every input from the scene log and call back into MemoryManager;
no graph state is touched directly here.

Phase 1 (the per-NPC summary memory) is one LLM batch call per scene;
:func:`run_summary_phase` wraps it so a failure there does not abort
the resilient significant-event phase (after which the scene-swap
caller wipes the action log).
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

    Keeps the public function signature within the WPS argument-count
    budget while still carrying every field the two phases need.

    ``player_appearance`` is the player's visible description (from
    :func:`cast.player_context.format_player_appearance`). When set,
    player entries in the summariser transcript are rendered through
    :class:`cast.player_context.PlayerUtterance` so the resulting
    memory node reads "the foreign Slav in dark furs threatened me"
    instead of "someone threatened me" — anchoring long-term recall
    on who the player visibly was.
    """

    entries: list[SceneActionEntry]
    present_npc_uuids: list[UUID]
    game_time: float
    location_id: UUID | None
    player_subject_id: UUID | None
    player_appearance: str | None = None


async def consolidate_scene(manager: MemoryManager, request: SceneConsolidationRequest) -> None:
    """Persist the per-scene action log into long-term memory.

    Two phases run in order:

    1. **Per-NPC summary.** One ``PERSONAL_EXPERIENCE`` node per NPC
       present at scene end, produced by
       :meth:`MemoryManager.summarize_interactions_batch` over a
       transcript scoped to that NPC's presence window. Routine-dialogue
       salience. Made non-fatal to phase 2 (see
       :func:`run_summary_phase`).
    2. **Significant events.** One LOCAL node per
       :class:`SceneActionEntry` flagged ``significant`` and NOT
       already persisted by combat / witness hooks
       (``metadata['already_persisted']``). Each shared node is
       witnessed by every present NPC. Phase 2 entries fan out via
       :func:`asyncio.gather` so a long log does not serialise.

    No-op when the log is empty or no NPC was present.
    """
    if not request.entries or not request.present_npc_uuids:
        return
    await run_summary_phase(manager, request)
    await _significant_phase(manager, request)


async def run_summary_phase(manager: MemoryManager, request: SceneConsolidationRequest) -> None:
    """Run phase 1, swallowing its failure so phase 2 still persists.

    Phase 1 is a single LLM batch call; a timeout or rate-limit there
    must not abort consolidation, because the scene-swap caller wipes
    the action log immediately after this returns — a propagated
    phase-1 error would skip the resilient significant-event phase and
    permanently lose every combat / intimidation / witness node.
    ``CancelledError`` still propagates so cooperative cancellation is
    not silently turned into a log line.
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
    """Write one summary memory per present NPC.

    Each NPC's transcript is scoped to its **presence window**: entries
    from the start of the turn in which the NPC first appears (it acts,
    or is listed in an event's ``witness_ids``) through scene end. An
    NPC that never appears in the log gets no summary node — it was
    uninvolved. Anchoring on the turn rather than the exact entry keeps
    a replying NPC's memory of the player utterance it just answered
    (both share one ``game_clock`` — the clock advances once per turn).

    Tradeoff: an NPC present for entire *earlier* turns but with no
    signal in them starts remembering only from its first active turn.
    This narrow under-attribution is deliberate and preferred over the
    reverse — fabricating a first-person memory of events the NPC was
    not present for (e.g. an NPC who joined the scene at the end).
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
    """Index of the first entry where *npc_uuid* acts or is a witness.

    ``witness_ids`` are stored as strings on the entry metadata
    (JSONB-safe), so the UUID is stringified before the membership test.
    Returns ``None`` when the NPC never appears.
    """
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
    """Index of the first entry of the turn *npc_uuid* first appears in.

    The first-appearance index is walked back to the first entry
    sharing the matching entry's ``game_clock`` so the whole turn —
    including the player utterance the NPC reacted to — stays in the
    transcript. Returns ``None`` when the NPC never appears.
    """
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
    """Flatten the scene log into a transcript the summariser prompt can read.

    When ``player_appearance`` is supplied, player entries render
    through :func:`cast.player_context.render_player_entry` so the
    produced memory anchors on who the player visibly was.
    """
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
    # Best-effort: one failing event-node write must not abort the
    # siblings (they would otherwise complete a partial graph write that
    # the next scene swap re-attempts and double-writes). The scene-swap
    # caller clears the log even on failure, so swallow-and-log is safe.
    # ``CancelledError`` must propagate so cooperative cancellation is
    # not silently turned into a log line; ``logger.opt(exception=...)``
    # keeps the traceback even though we are outside the ``except``.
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
