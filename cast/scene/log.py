"""Append helpers for :class:`models.scene_action_log.SceneActionEntry`, plus the scene-swap consolidation hook.

Significance is rule-based: combat, intimidation wins, witnessed events and
aggressive player actions become individual memory nodes at scene end;
routine TALK / IDLE / MOVE / EXPLORE / LOOK / WAIT do not.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from loguru import logger

from cast.scene.player_context import PlayerUtterance, format_player_appearance, is_default_appearance
from knowledge import scene_consolidation
from knowledge.memory import MemoryManager
from models.game_state import GameState
from models.npc_card import NPCCard
from models.scene import Scene
from models.scene_action_log import ActorKind, SceneActionEntry

# Pure scene texture: kept in prompt history, never individual memory nodes.
_ROUTINE_ACTION_TYPES = frozenset(("TALK", "IDLE", "MOVE", "EXPLORE", "LOOK", "WAIT", "PLAYER_INPUT"))

_INTIMIDATION_WIN_OUTCOMES = ("actor_succeeds", "actor_dominates")


def render_scene_log_entry_body(
    entry: SceneActionEntry,
    player_appearance: str | None,
    max_desc_chars: int | None = None,
) -> str:
    """Render one entry as a single prompt line (no bullet or timestamp).

    Shared by the NPC turn prompt and the scene-end summariser so they cannot
    drift; ``max_desc_chars=None`` keeps the full description.
    """
    description = entry.description if max_desc_chars is None else entry.description[:max_desc_chars]
    if entry.actor_kind == ActorKind.PLAYER and player_appearance is not None:
        return PlayerUtterance(player_appearance, entry.action_type, description).render()
    speaker = entry.actor_name or entry.action_type or "Event"
    return f"{speaker}: {description}"


@dataclass(frozen=True)
class WitnessedEvent:
    """Bundle of inputs for :func:`append_event`."""

    event_type: str
    description: str
    witness_ids: list[UUID] = field(default_factory=list)
    target_uuid: UUID | None = None
    already_persisted: bool = False


def append_player_action(
    game_state: GameState,
    action_type: str,
    description: str,
    is_aggressive: bool = False,
) -> None:
    """Record a player action at the head of this turn's resolution."""
    action_type = action_type or "PLAYER_INPUT"
    entry = SceneActionEntry(
        actor_kind=ActorKind.PLAYER,
        actor_uuid=game_state.player.uuid,
        actor_name=game_state.player.name,
        action_type=action_type,
        description=description,
        game_clock=game_state.game_clock,
        significant=is_aggressive and action_type not in _ROUTINE_ACTION_TYPES,
        metadata={"player_is_aggressive": True} if is_aggressive else {},
    )
    game_state.scene_action_log.append(entry)


def append_npc_action(
    game_state: GameState,
    npc: NPCCard,
    action_type: str,
    description: str,
    *,
    target_name: str | None = None,
    contest_outcome: str | None = None,
) -> None:
    """Record one NPC action; ``contest_outcome`` is the ``ContestOutcome`` value of its dice roll, if any."""
    won_intimidation = action_type == "INTIMIDATE" and contest_outcome in _INTIMIDATION_WIN_OUTCOMES
    entry = SceneActionEntry(
        actor_kind=ActorKind.NPC,
        actor_uuid=npc.uuid,
        actor_name=npc.name,
        action_type=action_type,
        description=description,
        target_name=target_name,
        game_clock=game_state.game_clock,
        significant=action_type == "ATTACK" or won_intimidation,
        metadata={} if contest_outcome is None else {"contest_outcome": contest_outcome},
    )
    game_state.scene_action_log.append(entry)


def append_npc_dialogue(game_state: GameState, npc: NPCCard, response: str) -> None:
    """Record an NPC's reply on the player's TALK turn."""
    append_npc_action(game_state, npc, "TALK", response, target_name=game_state.player.name)


def append_event(game_state: GameState, event: WitnessedEvent) -> None:
    """Record an ambient witnessed event (combat, vandalism, etc.).

    ``already_persisted=True`` marks entries already written as long-term nodes so the consolidator skips them.
    """
    metadata: dict[str, Any] = {}
    if event.already_persisted:
        metadata["already_persisted"] = True
    if event.witness_ids:
        metadata["witness_ids"] = [str(wid) for wid in event.witness_ids]
    entry = SceneActionEntry(
        actor_kind=ActorKind.EVENT,
        actor_name="",
        action_type=event.event_type,
        description=event.description,
        target_uuid=event.target_uuid,
        game_clock=game_state.game_clock,
        significant=True,
        metadata=metadata,
    )
    game_state.scene_action_log.append(entry)


async def consolidate_outgoing_scene(
    memory_manager: MemoryManager,
    game_state: GameState,
    outgoing_scene: Scene | None,
    entries: list[SceneActionEntry] | None = None,
) -> None:
    """Persist the outgoing scene's action log, if any.

    ``entries`` is the retired scene's log snapshot; without it the live ``scene_action_log`` is used.
    """
    log_entries = game_state.scene_action_log if entries is None else entries
    if outgoing_scene is None or not log_entries:
        return
    present_npc_uuids = _present_npc_uuids(outgoing_scene, game_state)
    if not present_npc_uuids:
        # Non-empty log but zero resolved NPCs: the caller wipes the
        # log next, so this is a real loss, not a quiet no-op.
        logger.warning(
            "Scene action log has {} entries but no present NPC resolved at swap "
            "(location={}); scene memory will be dropped",
            len(log_entries),
            outgoing_scene.location_id,
        )
        return
    appearance = format_player_appearance(game_state.player)
    request = scene_consolidation.SceneConsolidationRequest(
        entries=log_entries,
        present_npc_uuids=present_npc_uuids,
        game_time=game_state.game_clock,
        location_id=outgoing_scene.location_id,
        player_subject_id=game_state.player.uuid,
        player_appearance=None if is_default_appearance(appearance) else appearance,
    )
    await scene_consolidation.consolidate_scene(memory_manager, request)


def _present_npc_uuids(scene: Scene, game_state: GameState) -> list[UUID]:
    """Return UUIDs of fully-initialised NPCs currently in *scene*.

    Warns on a partial drop (an actor-registry desync that would otherwise be
    silent); the all-dropped case is warned about by the caller.
    """
    present: list[UUID] = []
    dropped: list[UUID | None] = []
    for snpc in scene.npcs_present:
        if snpc.uuid is not None and snpc.uuid in game_state.npcs:
            present.append(snpc.uuid)
        else:
            dropped.append(snpc.uuid)
    if dropped and present:
        logger.warning(
            "Scene consolidation dropped {} unregistered NPC(s) {} at swap "
            "(location={}); their scene memory will be lost",
            len(dropped),
            dropped,
            scene.location_id,
        )
    return present
