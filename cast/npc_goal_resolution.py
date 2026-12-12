"""Goal bookkeeping after NPC actions and Chronicler goal write-back.

When an NPC's autonomous action lands a contest, three things must
happen so the world stays coherent:

1. The target's physical status (or mood, for non-combat outcomes) must
   reflect the dice (:mod:`cast.npc_combat`).
2. The clash must persist as a knowledge-graph node so co-located NPCs
   carry it as personal memory and downstream queries find it.
3. The actor's :class:`~models.goal.Goal` must advance — turns_pursued
   bumps, last_attempted_action records the choice, and on a kill the
   matching :class:`~models.world_state.WorldThread` flips to resolved.
   When both tactical and life KILL goals target the same victim they
   both flip together so neither tier keeps ticking.

The per-action chain is sequential rather than ``asyncio.gather``-based
so two NPCs targeting the same victim cannot race on ``physical_status``
mutation across an ``await`` point.

:func:`apply_goal_drafts` / :func:`apply_goal_updates` stamp
Chronicler-emitted life goals; both skip drafts that reference unknown
UUIDs (the chronicler must never invent NPCs out of thin air).
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Final
from uuid import UUID

from loguru import logger

from cast import npc_combat, npc_common, npc_goals
from cast.dice import ContestRoll, NPCAction
from cast.schemas.chronicler_response import GoalDraft, GoalUpdate
from models.game_state import GameState
from models.goal import Goal, GoalScope, GoalStatus
from models.npc_card import NPCCard

_STATUS_DEAD = "dead"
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
    """Advance the actor's active-tier goal counter and record this turn's choice.

    Operates on whichever tier :func:`select_active_goal` returns —
    tactical preferred over life — so a tactical DEFEND doesn't
    accidentally bump a long-running KILL's ``turns_pursued``.
    """
    goal = npc_goals.select_active_goal(actor)
    if goal is None:
        return
    goal.turns_pursued += 1
    goal.last_attempted_action = action_type
    goal.record_progress("{0}: {1}".format(action_type, action_description))


def maybe_complete_kill_goal(actor: NPCCard, target: NPCCard, game_state: GameState) -> None:
    """Flip every matching KILL goal + open thread when ``target`` ends up dead.

    Both tiers are inspected via :func:`kill_goals_targeting`: a
    co-targeting tactical and life KILL flip together so the off-scene
    ticker and the Actor prompt agree that the vendetta is over.
    """
    if (target.physical_status or "").lower() != _STATUS_DEAD:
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
    """Resolve an NPC's active-goal target UUID to its display name.

    Returned name flows into the Actor's context so the prompt can
    address the target by name (the goal stores only a UUID). Tactical
    preferred over life via :func:`select_active_goal`, so the resolved
    name and the rendered goal block always reference the same tier.
    """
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


async def resolve_one_aftermath(
    aftermath: ActionAftermath,
    game_state: GameState,
    memory_manager: Any,
) -> None:
    """Predict outcome, persist memory, commit outcome, advance goal.

    Order matters and is atomic (see :func:`cast.npc_combat.apply_contest_aftermath`):
    a memory-write failure leaves the target untouched and the goal
    unadvanced — the player sees the engine error and the world stays
    consistent.
    """
    target = npc_common.find_npc_by_name(aftermath.target_name, game_state)
    if target is not None:
        await npc_combat.apply_contest_aftermath(
            (aftermath.actor, target),
            aftermath.contest_roll,
            game_state,
            memory_manager,
        )
    update_goal_progress(aftermath.actor, aftermath.action_type, aftermath.action_description)
    if target is not None:
        maybe_complete_kill_goal(aftermath.actor, target, game_state)
    npc_goals.maybe_complete_social_goal(aftermath.actor, game_state)


async def resolve_actions_aftermath(
    actions: list[NPCAction],
    game_state: GameState,
    memory_manager: Any,
) -> None:
    """Run the aftermath pipeline once per action, sequentially.

    Sequential execution avoids a race where two NPCs targeting the
    same victim concurrently mutate that victim's ``physical_status``
    across an ``await`` point — the second resumed coroutine could
    stomp the first's lethal outcome with a non-lethal one.
    """
    optional_aftermaths = [build_aftermath(action, game_state) for action in actions]
    aftermaths = [aftermath for aftermath in optional_aftermaths if aftermath is not None]
    await npc_common.run_sequential(
        aftermaths,
        lambda aftermath: resolve_one_aftermath(aftermath, game_state, memory_manager),
    )


# Status names the Chronicler may emit. ``MappingProxyType`` keeps it
# immutable, satisfying WPS407 without a private wrapper.
_STATUS_BY_NAME: MappingProxyType[str, GoalStatus] = MappingProxyType(
    {
        "abandoned": GoalStatus.ABANDONED,
        "blocked": GoalStatus.BLOCKED,
    },
)


def _draft_skip_reason(draft: GoalDraft, npcs: dict[UUID, NPCCard]) -> str | None:
    """Return a one-line reason if ``draft`` must be skipped, else ``None``.

    Three skip causes: unknown ``npc_uuid``, unknown ``target_uuid``,
    or the named NPC already carries an ACTIVE life goal. Combining
    them into one validator keeps :func:`apply_goal_drafts` linear.
    """
    npc = npcs.get(draft.npc_uuid)
    if npc is None:
        return "unknown npc_uuid '{0}'".format(draft.npc_uuid)
    if draft.target_uuid is not None and draft.target_uuid not in npcs:
        return "unknown target_uuid '{0}' for npc '{1}'".format(draft.target_uuid, draft.npc_uuid)
    if npc.life_goal is not None and npc.life_goal.status is GoalStatus.ACTIVE:
        return "npc '{0}' already carries ACTIVE life_goal".format(draft.npc_uuid)
    return None


def apply_goal_drafts(npcs: dict[UUID, NPCCard], drafts: list[GoalDraft]) -> None:
    """Stamp each valid :class:`GoalDraft` onto its named NPC's life slot.

    Validation lives in :func:`_draft_skip_reason`; on any reason the
    draft is logged and dropped. Refuses to overwrite an NPC's ACTIVE
    life goal so a Chronicler hallucination cannot derail a vendetta
    in flight.
    """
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
