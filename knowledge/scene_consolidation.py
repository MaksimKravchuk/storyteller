"""Scene-end consolidation of the per-scene action log into long-term memory.

Both phases read only the scene log and call back into MemoryManager; no graph state is touched here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

from loguru import logger

from knowledge import salience as salience_presets
from knowledge.memory_slots import MemoryEvent, MemorySlots
from knowledge.node import KnowledgeScope
from models.scene_action_log import SceneActionEntry

if TYPE_CHECKING:
    from knowledge.memory import DialoguePair, MemoryManager

# Caps the description in the phase-2 failure log (the only forensic
# trail for a silently-lost combat / intimidation memory).
_DESC_PREVIEW_CHARS = 120

_SALIENCE_BY_ACTION = {"ATTACK": salience_presets.COMBAT, "INTIMIDATE": salience_presets.RETALIATION}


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

    Phase 1 writes one ``PERSONAL_EXPERIENCE`` summary per present NPC; phase 2 writes one shared LOCAL
    node per ``significant`` entry not ``already_persisted`` by combat / witness hooks.

    The caller wipes the action log right after this returns, so a phase 1 failure is only logged:
    propagating it would permanently lose every phase 2 node.
    """
    if not request.entries or not request.present_npc_uuids:
        return
    try:
        await _summary_phase(manager, request)
    except Exception:
        logger.exception(
            "Scene per-NPC summary phase failed; significant events still persist (entries={}, npcs={}, location={})",
            len(request.entries),
            len(request.present_npc_uuids),
            request.location_id,
        )
    _significant_phase(manager, request)


async def _summary_phase(manager: MemoryManager, request: SceneConsolidationRequest) -> None:
    """Write one summary memory per NPC, scoped to its presence window."""
    from cast.scene.log import render_scene_log_entry_body

    pairs: list[DialoguePair] = []
    for npc_uuid in request.present_npc_uuids:
        start = _presence_start_index(request.entries, npc_uuid)
        if start is not None:
            lines = [render_scene_log_entry_body(entry, request.player_appearance) for entry in request.entries[start:]]
            pairs.append((npc_uuid, "\n".join(lines)))
    if pairs:
        await manager.summarize_interactions_batch(
            pairs,
            game_time=request.game_time,
            location_id=request.location_id,
            salience=salience_presets.ROUTINE_DIALOGUE,
            subject_id=request.player_subject_id,
        )


def _presence_start_index(entries: list[SceneActionEntry], npc_uuid: UUID) -> int | None:
    """Index of the first entry of the turn (same ``game_clock``) in which the NPC first acts or witnesses.

    Starting at the turn keeps the utterance a reply answers. Under-attributing earlier silent turns is
    deliberate: it beats fabricating first-person memories of events the NPC missed.
    """
    witness_key = str(npc_uuid)  # ``witness_ids`` are JSONB strings
    for start, entry in enumerate(entries):
        if entry.actor_uuid == npc_uuid or witness_key in entry.metadata.get("witness_ids", ()):
            while start > 0 and entries[start - 1].game_clock == entry.game_clock:
                start -= 1
            return start
    return None


def _significant_phase(manager: MemoryManager, request: SceneConsolidationRequest) -> None:
    """Best-effort: one failing write must not abort its siblings; the caller clears the log anyway."""
    for entry in request.entries:
        if not entry.significant or entry.metadata.get("already_persisted"):
            continue
        try:
            manager.create_memory_from_event(
                MemoryEvent(
                    event_description=entry.description,
                    witness_ids=request.present_npc_uuids,
                    scope=KnowledgeScope.LOCAL,
                    location_id=request.location_id,
                    game_time=entry.game_clock,
                    salience=_SALIENCE_BY_ACTION.get(entry.action_type, salience_presets.OBJECT_INTERACTION),
                    slots=MemorySlots(
                        subject=entry.actor_name or None,
                        object=entry.target_name,
                        action=entry.action_type.lower() or None,
                    ),
                    subject_id=entry.actor_uuid,
                ),
            )
        except Exception:
            logger.exception(
                "Significant-event consolidation failed (action={} actor={} target={} location={} clock={} desc={!r})",
                entry.action_type,
                entry.actor_name or "event",
                entry.target_name,
                request.location_id,
                entry.game_clock,
                entry.description[:_DESC_PREVIEW_CHARS],
            )
