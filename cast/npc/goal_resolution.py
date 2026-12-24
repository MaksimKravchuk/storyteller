"""Goal bookkeeping after NPC actions and Chronicler goal write-back.

After an NPC action: apply the contest outcome, advance the active goal, and
resolve KILL goals + their world thread on a death. Chronicler goal drafts and
updates referencing unknown UUIDs are skipped.
"""

from __future__ import annotations

from uuid import UUID

from loguru import logger

from cast.npc.combat import CombatEvent, apply_contest_aftermath
from cast.npc.common import find_npc_by_name
from cast.npc.dice import NPCAction
from cast.npc.goals import is_active, maybe_complete_social_goal, select_active_goal
from cast.scene.wait_detection import is_dead
from cast.schemas.chronicler_response import GoalDraft, GoalUpdate
from knowledge.memory import MemoryManager
from models.game_state import GameState
from models.goal import Goal, GoalKind, GoalScope, GoalStatus
from models.npc_card import NPCCard


def update_goal_progress(actor: NPCCard, action_type: str, action_description: str) -> None:
    """Advance the actor's active-tier goal (tactical over life) and record this turn's choice."""
    goal = select_active_goal(actor)
    if goal is None:
        return
    goal.turns_pursued += 1
    goal.last_attempted_action = action_type
    goal.record_progress(f"{action_type}: {action_description}")


def maybe_complete_kill_goal(actor: NPCCard, target: NPCCard, game_state: GameState) -> None:
    """Complete every matching KILL goal (both tiers) and resolve the open thread when ``target`` is dead."""
    if not is_dead(target):
        return
    matched = [
        goal
        for goal in (actor.tactical_goal, actor.life_goal)
        if is_active(goal) and goal.kind is GoalKind.KILL and goal.target_uuid == target.uuid
    ]
    if not matched:
        return
    for goal in matched:
        goal.status = GoalStatus.COMPLETED
    for thread in game_state.world_state.threads:
        if thread.status == "open" and {actor.uuid, target.uuid} <= set(thread.involved_npcs):
            thread.status = "resolved"


def resolve_goal_target_name(npc: NPCCard, game_state: GameState) -> str | None:
    """Resolve an NPC's active-goal target UUID to its display name for the Actor prompt."""
    goal = select_active_goal(npc)
    if goal is None or not goal.target_uuid:
        return None
    target_npc = game_state.npcs.get(goal.target_uuid)
    return target_npc.name if target_npc else None


def resolve_actions_aftermath(
    actions: list[NPCAction],
    game_state: GameState,
    memory_manager: MemoryManager | None,
) -> list[tuple[NPCAction, CombatEvent | None]]:
    """Pair each action with its committed outcome in order, so later attackers see earlier kills."""
    resolved: list[tuple[NPCAction, CombatEvent | None]] = []
    for action in actions:
        actor = game_state.npcs.get(action.npc_uuid)
        event = None if actor is None else _resolve_aftermath(actor, action, game_state, memory_manager)
        resolved.append((action, event))
    return resolved


def _resolve_aftermath(
    actor: NPCCard,
    action: NPCAction,
    game_state: GameState,
    memory_manager: MemoryManager | None,
) -> CombatEvent | None:
    """Apply the contest outcome, then advance the goal.

    A memory-write failure leaves the target untouched and the goal unadvanced.
    """
    target = find_npc_by_name(action.target, game_state)
    event = None
    if target is not None:
        event = apply_contest_aftermath(actor, target, action.contest_roll, game_state, memory_manager)
    update_goal_progress(actor, action.action_type, action.action_description)
    if target is not None:
        maybe_complete_kill_goal(actor, target, game_state)
    maybe_complete_social_goal(actor, game_state)
    return event


def _draft_skip_reason(draft: GoalDraft, npcs: dict[UUID, NPCCard]) -> str | None:
    """Return why ``draft`` must be skipped (unknown UUIDs or an ACTIVE life goal), else ``None``."""
    npc = npcs.get(draft.npc_uuid)
    if npc is None:
        return f"unknown npc_uuid '{draft.npc_uuid}'"
    if draft.target_uuid is not None and draft.target_uuid not in npcs:
        return f"unknown target_uuid '{draft.target_uuid}' for npc '{draft.npc_uuid}'"
    if is_active(npc.life_goal):
        return f"npc '{draft.npc_uuid}' already carries ACTIVE life_goal"
    return None


def apply_goal_drafts(npcs: dict[UUID, NPCCard], drafts: list[GoalDraft]) -> None:
    """Stamp each valid :class:`GoalDraft` onto its NPC's life slot; never overwrite an ACTIVE goal."""
    for draft in drafts:
        skip_reason = _draft_skip_reason(draft, npcs)
        if skip_reason is not None:
            logger.warning("Chronicler GoalDraft skipped: {0}", skip_reason)
            continue
        npcs[draft.npc_uuid].life_goal = Goal(
            scope=GoalScope.LIFE,
            kind=draft.kind,
            description=draft.description,
            target_uuid=draft.target_uuid,
        )


def apply_goal_updates(npcs: dict[UUID, NPCCard], updates: list[GoalUpdate]) -> None:
    """Flip each named NPC's ACTIVE life goal to the Chronicler's status."""
    for update in updates:
        npc = npcs.get(update.npc_uuid)
        if npc is None:
            logger.warning("Chronicler GoalUpdate references unknown npc_uuid '{0}'; skipping", update.npc_uuid)
            continue
        goal = npc.life_goal
        if not is_active(goal):
            continue
        goal.status = GoalStatus(update.status)
        if update.reason:
            goal.record_progress(f"chronicler {update.status}: {update.reason}")
