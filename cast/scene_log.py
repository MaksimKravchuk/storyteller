"""Append helpers for :class:`models.scene_action_log.SceneActionEntry`.

Every site that produces a player action, an NPC action/dialogue, or
an ambient witnessed event calls one of the ``append_*`` helpers here.

Significance classification (:func:`classify_significance`) is rule-based
for v1: combat, intimidation wins, witnessed events, and aggressive player
actions become individual long-term memory nodes at scene end; routine
TALK / IDLE / MOVE / EXPLORE / LOOK / WAIT do not.

:func:`consolidate_outgoing_scene` is the scene-swap hook: before a scene
is replaced on ``GameState`` its action log is handed to
:func:`knowledge.scene_consolidation.consolidate_scene`, so per-NPC summary
memories and significant-event nodes land in the long-term graph.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from loguru import logger

from cast.player_context import format_player_appearance, is_default_appearance, render_player_entry
from knowledge import scene_consolidation
from knowledge.memory import MemoryManager
from models.game_state import GameState
from models.scene_action_log import ActorKind, SceneActionEntry

# Action types that never become individual memory nodes — pure scene
# texture, present in the prompt history but skipped by Phase 2 of
# scene-end consolidation.
_ROUTINE_ACTION_TYPES: frozenset[str] = frozenset(
    ("TALK", "IDLE", "MOVE", "EXPLORE", "LOOK", "WAIT", "PLAYER_INPUT"),
)

# NPC action types that are always significant when carried out.
_SIGNIFICANT_NPC_ACTION_TYPES: frozenset[str] = frozenset(("ATTACK",))

_INTIMIDATION_WIN_OUTCOMES: frozenset[str] = frozenset(("actor_succeeds", "actor_dominates"))


def _is_intimidation_win(action_type: str, metadata: dict[str, Any]) -> bool:
    """Return True for a successful INTIMIDATE — actor-side win."""
    if action_type != "INTIMIDATE":
        return False
    outcome = metadata.get("contest_outcome")
    return outcome in _INTIMIDATION_WIN_OUTCOMES


def classify_significance(
    actor_kind: ActorKind,
    action_type: str,
    metadata: dict[str, Any],
) -> bool:
    """Decide whether an entry should also become an individual memory node."""
    if action_type in _ROUTINE_ACTION_TYPES:
        return False
    if actor_kind == ActorKind.EVENT:
        return True
    if actor_kind == ActorKind.NPC and action_type in _SIGNIFICANT_NPC_ACTION_TYPES:
        return True
    if metadata.get("player_is_aggressive"):
        return True
    return _is_intimidation_win(action_type, metadata)


def render_scene_log_entry_body(
    entry: SceneActionEntry,
    player_appearance: str | None,
    max_desc_chars: int | None = None,
) -> str:
    """Render one entry as a single prompt line (no bullet or timestamp).

    Player entries funnel through :func:`render_player_entry` when an
    appearance is supplied; otherwise the entry falls back to the bare
    ``{speaker}: {desc}`` form. Shared by the NPC turn prompt
    (:mod:`cast.npc_turn`) and the scene-end summariser transcript
    (:mod:`knowledge.scene_consolidation`) so the two surfaces cannot
    drift. ``max_desc_chars`` truncates the description for the
    length-capped NPC prompt; the summariser passes ``None`` to keep
    the full text.
    """
    description = entry.description if max_desc_chars is None else entry.description[:max_desc_chars]
    if entry.actor_kind == ActorKind.PLAYER and player_appearance is not None:
        return render_player_entry(entry.action_type, description, player_appearance)
    speaker = entry.actor_name or entry.action_type or "Event"
    return "{speaker}: {desc}".format(speaker=speaker, desc=description)


@dataclass(frozen=True)
class WitnessedEvent:
    """Bundle of inputs for :func:`append_event`.

    Keeps the helper signature inside the WPS argument-count budget
    while still carrying the witness list and ``already_persisted``
    de-dup flag the consolidator needs.
    """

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
    metadata: dict[str, Any] = {}
    if is_aggressive:
        metadata["player_is_aggressive"] = True
    resolved_action_type = action_type or "PLAYER_INPUT"
    entry = SceneActionEntry(
        actor_kind=ActorKind.PLAYER,
        actor_uuid=game_state.player.uuid,
        actor_name=game_state.player.name,
        action_type=resolved_action_type,
        description=description,
        game_clock=game_state.game_clock,
        significant=classify_significance(ActorKind.PLAYER, resolved_action_type, metadata),
        metadata=metadata,
    )
    game_state.scene_action_log.append(entry)


def append_npc_action(
    game_state: GameState,
    npc: Any,
    action: Any,
) -> None:
    """Record one NPC's autonomous turn outcome."""
    metadata: dict[str, Any] = {}
    if action.contest_roll is not None:
        metadata["contest_outcome"] = action.contest_roll.outcome.value
    target_name = action.target if isinstance(action.target, str) else None
    entry = SceneActionEntry(
        actor_kind=ActorKind.NPC,
        actor_uuid=npc.uuid,
        actor_name=npc.name,
        action_type=action.action_type,
        description=action.action_description,
        target_name=target_name,
        game_clock=game_state.game_clock,
        significant=classify_significance(ActorKind.NPC, action.action_type, metadata),
        metadata=metadata,
    )
    game_state.scene_action_log.append(entry)


def append_npc_dialogue(
    game_state: GameState,
    npc: Any,
    response: str,
) -> None:
    """Record an NPC's reply on the player's TALK turn."""
    entry = SceneActionEntry(
        actor_kind=ActorKind.NPC,
        actor_uuid=npc.uuid,
        actor_name=npc.name,
        action_type="TALK",
        description=response,
        target_name=game_state.player.name,
        game_clock=game_state.game_clock,
        significant=False,
        metadata={},
    )
    game_state.scene_action_log.append(entry)


def append_event(
    game_state: GameState,
    event: WitnessedEvent,
) -> None:
    """Record an ambient witnessed event (combat, vandalism, etc.).

    ``event.already_persisted=True`` flags entries whose author already
    wrote a long-term node via
    :meth:`MemoryManager.create_memory_from_event` so the scene-end
    consolidator can skip them.
    """
    metadata = _event_metadata(event)
    entry = SceneActionEntry(
        actor_kind=ActorKind.EVENT,
        actor_uuid=None,
        actor_name="",
        action_type=event.event_type,
        description=event.description,
        target_uuid=event.target_uuid,
        game_clock=game_state.game_clock,
        significant=classify_significance(ActorKind.EVENT, event.event_type, metadata),
        metadata=metadata,
    )
    game_state.scene_action_log.append(entry)


def _event_metadata(event: WitnessedEvent) -> dict[str, Any]:
    """Build the JSON-safe metadata blob attached to a witnessed-event entry."""
    metadata: dict[str, Any] = {}
    if event.already_persisted:
        metadata["already_persisted"] = True
    if event.witness_ids:
        metadata["witness_ids"] = [str(wid) for wid in event.witness_ids]
    return metadata


async def consolidate_outgoing_scene(
    memory_manager: MemoryManager,
    game_state: GameState,
    outgoing_scene: Any,
) -> None:
    """Persist the outgoing scene's action log, if any, then return.

    No-op when there is no outgoing scene yet (first turn) or the log
    is empty. Caller is expected to clear
    ``game_state.scene_action_log`` immediately after this returns.
    """
    if outgoing_scene is None or not game_state.scene_action_log:
        return
    present_npc_uuids = _present_npc_uuids(outgoing_scene, game_state)
    if not present_npc_uuids:
        # Non-empty log but zero resolved NPCs: the caller wipes the
        # log next, so this is a real loss, not a quiet no-op.
        logger.warning(
            "Scene action log has {} entries but no present NPC resolved at swap "
            "(location={}); scene memory will be dropped",
            len(game_state.scene_action_log),
            outgoing_scene.location_id,
        )
        return
    request = scene_consolidation.SceneConsolidationRequest(
        entries=game_state.scene_action_log,
        present_npc_uuids=present_npc_uuids,
        game_time=game_state.game_clock,
        location_id=outgoing_scene.location_id,
        player_subject_id=game_state.player.uuid,
        player_appearance=_player_appearance_for_summary(game_state),
    )
    await scene_consolidation.consolidate_scene(memory_manager, request)


def _player_appearance_for_summary(game_state: GameState) -> str | None:
    """Return the player's visible appearance, or ``None`` when uninformative.

    The placeholder ``unremarkable`` adds no information the summariser
    couldn't infer from the bare transcript, so we return ``None`` and
    let the rendered log fall back to the bare ``Player: ...`` form.
    """
    appearance = format_player_appearance(game_state.player)
    if is_default_appearance(appearance):
        return None
    return appearance


def _present_npc_uuids(scene: Any, game_state: GameState) -> list[UUID]:
    """Return UUIDs of fully-initialised NPCs currently in *scene*.

    A *partial* drop (some present NPCs registered, some not) is the
    same actor-registry desync the rest of this PR hardens against. The
    survivors still consolidate, so it would otherwise be silent: warn
    with the dropped UUIDs. The all-dropped case is already covered by
    the zero-witness warning in :func:`consolidate_outgoing_scene`, so
    only warn here when at least one NPC survived.
    """
    npcs = game_state.npcs
    present: list[UUID] = []
    dropped: list[UUID | None] = []
    for snpc in scene.npcs_present:
        if _is_initialised_npc(snpc, npcs):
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


def _is_initialised_npc(snpc: Any, npcs: dict[UUID, Any]) -> bool:
    """Return True when *snpc* is a registered NPC fully present in the scene."""
    return snpc.uuid is not None and snpc.uuid in npcs
