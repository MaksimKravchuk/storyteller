"""Goal bookkeeping after NPC actions and Chronicler goal write-back.

After an NPC action: apply the contest outcome, advance the active goal, and
resolve KILL goals + their world thread on a death. Chronicler goal drafts and
updates referencing unknown UUIDs are skipped.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Final
from uuid import UUID

from loguru import logger

from cast.npc import combat as npc_combat, common as npc_common, goals as npc_goals
from cast.npc.dice import ContestRoll, NPCAction
from cast.schemas.chronicler_response import GoalDraft, GoalUpdate
from models.game_state import GameState
from models.goal import Goal, GoalScope, GoalStatus
from models.npc_card import NPCCard

_THREAD_OPEN: Final = "open"
_THREAD_RESOLVED: Final = "resolved"


@dataclass(frozen=True)
class ActionAftermath:
    """Bundle of inputs for one NPC action's post-resolution pass."""

    actor: NPCCard
    action_type: str
    action_description: str
    target_name: str | None
    contest_roll: ContestRoll | None


def update_goal_progress(actor: NPCCard, action_type: str, action_description: str) -> None:
    """Advance the actor's active-tier goal (tactical over life) and record this turn's choice."""
    goal = npc_goals.select_active_goal(actor)
    if goal is None:
        return
    goal.turns_pursued += 1
    goal.last_attempted_action = action_type
    goal.record_progress("{0}: {1}".format(action_type, action_description))


def maybe_complete_kill_goal(actor: NPCCard, target: NPCCard, game_state: GameState) -> None:
    """Complete every matching KILL goal (both tiers) and resolve the open thread when ``target`` is dead."""
    if not npc_common.is_dead(target):
        return
    matched = npc_goals.kill_goals_targeting(actor, target.uuid)
    if not matched:
        return
    for goal in matched:
        goal.status = GoalStatus.COMPLETED
    for thread in game_state.world_state.threads:
        joined = actor.uuid in thread.involved_npcs and target.uuid in thread.involved_npcs
        if thread.status == _THREAD_OPEN and joined:
            thread.status = _THREAD_RESOLVED


def resolve_goal_target_name(npc: Any, game_state: GameState) -> str | None:
    """Resolve an NPC's active-goal target UUID to its display name for the Actor prompt."""
    goal = npc_goals.select_active_goal(npc)
    if goal is None or not goal.target_uuid:
        return None
    target_npc = game_state.npcs.get(goal.target_uuid)
    return target_npc.name if target_npc else None


def build_aftermath(action: NPCAction, game_state: GameState) -> ActionAftermath | None:
    """Bundle one ``NPCAction`` into an :class:`ActionAftermath`, or ``None`` for an unknown actor."""
    actor = game_state.npcs.get(action.npc_uuid)
    if actor is None:
        return None
    return ActionAftermath(
        actor=actor,
        action_type=action.action_type,
        action_description=action.action_description,
        target_name=action.target,
        contest_roll=action.contest_roll,
    )


def resolve_one_aftermath(
    aftermath: ActionAftermath,
    game_state: GameState,
    memory_manager: Any,
) -> npc_combat.CombatEvent | None:
    """Apply the contest outcome, then advance the goal.

    A memory-write failure leaves the target untouched and the goal unadvanced.
    """
    target = npc_common.find_npc_by_name(aftermath.target_name, game_state)
    event = None
    if target is not None:
        event = npc_combat.apply_contest_aftermath(
            (aftermath.actor, target),
            aftermath.contest_roll,
            game_state,
            memory_manager,
        )
    update_goal_progress(aftermath.actor, aftermath.action_type, aftermath.action_description)
    if target is not None:
        maybe_complete_kill_goal(aftermath.actor, target, game_state)
    npc_goals.maybe_complete_social_goal(aftermath.actor, game_state)
    return event


def resolve_actions_aftermath(
    actions: list[NPCAction],
    game_state: GameState,
    memory_manager: Any,
) -> list[tuple[NPCAction, npc_combat.CombatEvent | None]]:
    """Pair each action with its committed outcome in order, so later attackers see earlier kills."""
    resolved = []
    for action in actions:
        aftermath = build_aftermath(action, game_state)
        event = None if aftermath is None else resolve_one_aftermath(aftermath, game_state, memory_manager)
        resolved.append((action, event))
    return resolved


# Status names the Chronicler may emit.
_STATUS_BY_NAME: MappingProxyType[str, GoalStatus] = MappingProxyType(
    {
        "abandoned": GoalStatus.ABANDONED,
        "blocked": GoalStatus.BLOCKED,
    },
)


def _draft_skip_reason(draft: GoalDraft, npcs: dict[UUID, NPCCard]) -> str | None:
    """Return why ``draft`` must be skipped (unknown UUIDs or an ACTIVE life goal), else ``None``."""
    npc = npcs.get(draft.npc_uuid)
    if npc is None:
        return "unknown npc_uuid '{0}'".format(draft.npc_uuid)
    if draft.target_uuid is not None and draft.target_uuid not in npcs:
        return "unknown target_uuid '{0}' for npc '{1}'".format(draft.target_uuid, draft.npc_uuid)
    if npc.life_goal is not None and npc.life_goal.status is GoalStatus.ACTIVE:
        return "npc '{0}' already carries ACTIVE life_goal".format(draft.npc_uuid)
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


def _apply_one_update(npcs: dict[UUID, NPCCard], update: GoalUpdate) -> None:
    """Flip one NPC's life-goal status if the NPC and an ACTIVE goal both exist."""
    npc = npcs.get(update.npc_uuid)
    if npc is None:
        logger.warning("Chronicler GoalUpdate references unknown npc_uuid '{0}'; skipping", update.npc_uuid)
        return
    goal = npc.life_goal
    if goal is None or goal.status is not GoalStatus.ACTIVE:
        return
    goal.status = _STATUS_BY_NAME[update.status]
    if update.reason:
        goal.record_progress("chronicler {0}: {1}".format(update.status, update.reason))


def apply_goal_updates(npcs: dict[UUID, NPCCard], updates: list[GoalUpdate]) -> None:
    """Apply each :class:`GoalUpdate` via :func:`_apply_one_update`."""
    for update in updates:
        _apply_one_update(npcs, update)
