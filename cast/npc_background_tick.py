"""Off-scene life-goal progression — the world breathes when the player isn't watching.

When the game clock advances by a meaningful amount (>= ``_MIN_HOURS``),
:class:`NPCBackgroundTicker` walks every NPC with an active
:class:`~models.goal.Goal` of scope ``LIFE`` who is **not** present in
the current scene and whose goal kind has a registered off-scene
resolver. Tactical goals are intentionally skipped — they live only a
handful of turns and exist to drive in-scene reactions, so ticking them
between scenes would be both noisy and out of character (a "DEFEND" goal
makes no sense across an off-scene hour).

Goal kinds are routed through ``_RESOLVERS``, a ``GoalKind → resolver``
dispatch table:

- ``KILL``: if the target is co-located, one combat contest is rolled and
  the outcome is applied via the same pipeline on-scene NPC turns use
  (:func:`cast.npc_combat.apply_contest_aftermath`), so a Brutus left alone
  with Marcus can finish what he started; otherwise the goal accrues a
  progress note. It never sets ``last_outcome``.
- ``PURSUE`` — caught up with the quarry, still tracking, or (when the
  quarry was killed by someone else) abandon the now-pointless chase.
- ``ACQUIRE`` — accrue progress and, after ``_ACQUIRE_TICKS_TO_SECURE``
  off-scene steps, secure the objective and complete the goal.
- ``REST`` — a recoverable physical status heals to ``healthy`` and the
  goal completes; an already-healthy rester just logs the lull.

Non-KILL resolvers never roll dice or touch the knowledge graph: each is a
pure-Python state step plus a structured :class:`~models.goal.OffSceneOutcome`
the Actor prompt renders (localized) when the NPC next shares a scene with
the player. Unmapped kinds, including social goals, are intentionally inert
off-scene. No resolver calls an LLM, so making more NPCs eligible adds
pure-Python work, not tokens.

Bounded: at most one resolver step per goal-holder per advance.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any
from uuid import UUID

from cast import npc_combat, npc_common, npc_goal_resolution
from cast.dice import CONTEST_SKILL_MAP, ContestRoll, ContestType, roll_contest
from cast.wait_detection import INCAPACITATING_STATES
from models.game_state import GameState
from models.goal import GoalKind, GoalStatus, OffSceneOutcome, OffSceneOutcomeKind
from models.npc_card import NPCCard

# Substrings that mark a physical status as recoverable by an off-scene
# REST step. Matched as stems so free-form statuses ("wounded left arm",
# "injured shoulder") that the Actor stores verbatim still heal.
_RECOVERABLE_STEMS: frozenset[str] = frozenset(
    ("wound", "injur", "hurt", "exhaust", "tired", "bleed", "sick"),
)

# Off-scene ACQUIRE steps needed before the objective is secured.
_ACQUIRE_TICKS_TO_SECURE = 3

_STATUS_DEAD = "dead"
_STATUS_HEALTHY = "healthy"


@dataclass(frozen=True)
class TickContext:
    """Read-only handle to the live state + memory a resolver needs.

    Passed to every resolver so the dispatch table can hold plain
    module-level functions (no bound methods, no protected-attribute
    reach-back into the ticker).
    """

    game_state: GameState
    memory: Any


# A goal-kind resolver: one deterministic off-scene step for an eligible NPC.
Resolver = Callable[[TickContext, NPCCard, float], Awaitable[None]]


def _goal_target_npc(actor: NPCCard, game_state: GameState) -> NPCCard | None:
    """Resolve the life-goal's target NPC by UUID, or ``None``."""
    goal = actor.life_goal
    if goal is None or not goal.target_uuid:
        return None
    return game_state.npcs.get(goal.target_uuid)


def co_located_target(actor: NPCCard, game_state: GameState) -> NPCCard | None:
    """Return the goal target iff it shares the actor's off-scene location."""
    target = _goal_target_npc(actor, game_state)
    if target is None or not target.location_id:
        return None
    if target.location_id != actor.location_id:
        return None
    return target


def record_offscreen_progress(
    actor: NPCCard,
    hours_advanced: float,
    note_suffix: str,
    *,
    outcome: OffSceneOutcome | None = None,
) -> None:
    """Bump the goal's turn counter and append a bounded progress note.

    ``note_suffix`` is the English audit line for ``progress_notes``
    (matching the existing note convention). ``outcome`` is the
    locale-agnostic structure the Actor prompt later renders; the KILL
    path passes ``None`` so its prompt body stays unchanged.
    """
    goal = actor.life_goal
    if goal is None:
        return
    goal.turns_pursued += 1
    if outcome is not None:
        goal.last_outcome = outcome
    goal.record_progress("offscreen wait ({0:.1f}h): {1}".format(hours_advanced, note_suffix))


async def resolve_pursue(ctx: TickContext, actor: NPCCard, hours_advanced: float) -> None:
    """Advance a PURSUE goal: caught up, still tracking, or quarry dead.

    The quarry is resolved once and reused for every branch — the
    co-location test compares its ``location_id`` directly rather than
    re-fetching it.
    """
    quarry = _goal_target_npc(actor, ctx.game_state)
    if quarry is None:
        outcome = OffSceneOutcome(kind=OffSceneOutcomeKind.PURSUE_TRACKING_UNKNOWN)
        record_offscreen_progress(actor, hours_advanced, "still tracking the quarry", outcome=outcome)
        return
    if (quarry.physical_status or "").lower() == _STATUS_DEAD:
        goal = actor.life_goal
        outcome = OffSceneOutcome(kind=OffSceneOutcomeKind.PURSUE_TARGET_DEAD, detail=quarry.name)
        note = "pursuit ended ({0} dead)".format(quarry.name)
        record_offscreen_progress(actor, hours_advanced, note, outcome=outcome)
        if goal is not None:
            goal.status = GoalStatus.ABANDONED
        return
    if quarry.location_id and quarry.location_id == actor.location_id:
        outcome = OffSceneOutcome(kind=OffSceneOutcomeKind.PURSUE_CAUGHT_UP, detail=quarry.name)
        record_offscreen_progress(actor, hours_advanced, "caught up with {0}".format(quarry.name), outcome=outcome)
        return
    outcome = OffSceneOutcome(kind=OffSceneOutcomeKind.PURSUE_TRACKING, detail=quarry.name)
    record_offscreen_progress(actor, hours_advanced, "still tracking {0}".format(quarry.name), outcome=outcome)


async def resolve_acquire(ctx: TickContext, actor: NPCCard, hours_advanced: float) -> None:
    """Advance an ACQUIRE goal; secure + complete it after enough steps."""
    goal = actor.life_goal
    if goal is None:
        return
    if goal.turns_pursued + 1 >= _ACQUIRE_TICKS_TO_SECURE:
        outcome = OffSceneOutcome(kind=OffSceneOutcomeKind.ACQUIRE_SECURED, detail=goal.description)
        record_offscreen_progress(actor, hours_advanced, "secured {0}".format(goal.description), outcome=outcome)
        goal.status = GoalStatus.COMPLETED
        return
    outcome = OffSceneOutcome(kind=OffSceneOutcomeKind.ACQUIRE_PROGRESS, detail=goal.description)
    note = "made headway toward {0}".format(goal.description)
    record_offscreen_progress(actor, hours_advanced, note, outcome=outcome)


async def resolve_rest(ctx: TickContext, actor: NPCCard, hours_advanced: float) -> None:
    """Advance a REST goal: heal a recoverable status, else log the lull."""
    goal = actor.life_goal
    if goal is None:
        return
    lowered = (actor.physical_status or "").lower()
    if any(stem in lowered for stem in _RECOVERABLE_STEMS):
        actor.physical_status = _STATUS_HEALTHY
        outcome = OffSceneOutcome(kind=OffSceneOutcomeKind.REST_RECOVERED)
        record_offscreen_progress(actor, hours_advanced, "rested and recovered", outcome=outcome)
        goal.status = GoalStatus.COMPLETED
        return
    outcome = OffSceneOutcome(kind=OffSceneOutcomeKind.REST_AT_EASE)
    record_offscreen_progress(actor, hours_advanced, "rested", outcome=outcome)


_NPC_SKIP_STATUSES: frozenset[str] = INCAPACITATING_STATES | frozenset((_STATUS_DEAD,))

# Skip ticks below 1h: short turns (TALK ~3 min, EXAMINE ~30s) are routine
# motion, not enough time for an off-scene NPC to commit to a goal step.
_MIN_HOURS = 1.0


def _scene_present_uuids(game_state: GameState) -> set[UUID]:
    scene = game_state.current_scene
    if scene is None:
        return set()
    return {snpc.uuid for snpc in scene.npcs_present if snpc.uuid is not None}


def _roll_offscreen_contest(actor: NPCCard, target: NPCCard, contest_type: ContestType) -> ContestRoll:
    actor_attr, target_attr = CONTEST_SKILL_MAP[contest_type]
    return roll_contest(
        contest_type=contest_type,
        actor_skill=int(actor.get_attribute(actor_attr, 1)),
        target_skill=int(target.get_attribute(target_attr, 1)),
    )


async def resolve_kill(ctx: TickContext, actor: NPCCard, hours_advanced: float) -> None:
    """Original KILL path: contest a co-located target, else record a wait.

    Preserved byte-for-byte (no ``last_outcome`` write) so the combat
    vendetta benchmarks stay identical.
    """
    target = co_located_target(actor, ctx.game_state)
    if target is None:
        record_offscreen_progress(actor, hours_advanced, "no co-located target")
        return
    contest_roll = _roll_offscreen_contest(actor, target, ContestType.COMBAT)
    await npc_combat.apply_contest_aftermath(
        (actor, target),
        contest_roll,
        ctx.game_state,
        ctx.memory,
        location_id=actor.location_id,
    )
    record_offscreen_progress(actor, hours_advanced, "contest vs {0}".format(target.name))
    npc_goal_resolution.maybe_complete_kill_goal(actor, target, ctx.game_state)


_RESOLVERS: MappingProxyType[GoalKind, Resolver] = MappingProxyType(
    {
        GoalKind.KILL: resolve_kill,
        GoalKind.PURSUE: resolve_pursue,
        GoalKind.ACQUIRE: resolve_acquire,
        GoalKind.REST: resolve_rest,
    },
)


def _is_eligible(npc: NPCCard, present_uuids: set[UUID]) -> bool:
    if npc.uuid in present_uuids:
        return False
    if (npc.physical_status or "").lower() in _NPC_SKIP_STATUSES:
        return False
    goal = npc.life_goal
    if goal is None or goal.status is not GoalStatus.ACTIVE:
        return False
    return goal.kind in _RESOLVERS


class NPCBackgroundTicker:
    """Run goal-driven off-scene NPC actions when the game clock advances."""

    def __init__(self, game_state: GameState, memory_manager: object) -> None:
        self._ctx = TickContext(game_state=game_state, memory=memory_manager)

    async def tick(self, hours_advanced: float) -> None:
        """Run one off-scene tick across every eligible NPC.

        Fast-path: scenarios without any goal-bearing NPC (the common
        case) skip the eligibility walk entirely. Sequential await via
        :func:`cast.npc_common.run_sequential` prevents two off-scene actors targeting the
        same victim from racing on ``physical_status`` mutation across
        the await point.
        """
        if hours_advanced < _MIN_HOURS:
            return
        game_state = self._ctx.game_state
        if not any(npc.life_goal for npc in game_state.npcs.values()):
            return
        present = _scene_present_uuids(game_state)
        eligible = [npc for npc in game_state.npcs.values() if _is_eligible(npc, present)]
        await npc_common.run_sequential(eligible, lambda actor: self._tick_one(actor, hours_advanced))

    async def _tick_one(self, actor: NPCCard, hours_advanced: float) -> None:
        # Re-check liveness: ``eligible`` is snapshotted before the loop, so
        # an earlier KILL resolver may have killed this actor mid-tick. A
        # corpse must not run its resolver (e.g. complete an ACQUIRE goal).
        if (actor.physical_status or "").lower() in _NPC_SKIP_STATUSES:
            return
        goal = actor.life_goal
        if goal is None:
            return
        resolver = _RESOLVERS.get(goal.kind)
        if resolver is None:
            return
        await resolver(self._ctx, actor, hours_advanced)
