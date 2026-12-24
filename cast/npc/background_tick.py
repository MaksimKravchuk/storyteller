"""Off-scene life-goal progression — the world breathes when the player isn't watching.

When the clock advances by >= ``_MIN_HOURS``, every off-scene NPC with an
active LIFE goal of a kind the ticker resolves takes one deterministic,
LLM-free step. Tactical goals are skipped: they only drive in-scene
reactions. KILL reuses the on-scene combat aftermath; the other resolvers
record an :class:`~models.goal.OffSceneOutcome` the Actor prompt renders later.
"""

from __future__ import annotations

from dataclasses import dataclass

from cast.npc.combat import apply_contest_aftermath
from cast.npc.common import can_act, initialised_scene_witnesses, roll_skill_contest
from cast.npc.dice import ContestType
from cast.npc.goal_resolution import maybe_complete_kill_goal
from cast.npc.goals import is_active
from cast.scene.wait_detection import is_dead
from knowledge.memory import MemoryManager
from models.game_state import GameState
from models.goal import Goal, GoalKind, GoalStatus, OffSceneOutcome, OffSceneOutcomeKind
from models.npc_card import NPCCard

# Substrings that mark a physical status as recoverable by an off-scene
# REST step. Matched as stems so free-form statuses ("wounded left arm",
# "injured shoulder") that the Actor stores verbatim still heal.
_RECOVERABLE_STEMS = ("wound", "injur", "hurt", "exhaust", "tired", "bleed", "sick")

# Off-scene ACQUIRE steps needed before the objective is secured.
_ACQUIRE_TICKS_TO_SECURE = 3

# Skip ticks below 1h: short turns (TALK ~3 min, EXAMINE ~30s) are routine
# motion, not enough time for an off-scene NPC to commit to a goal step.
_MIN_HOURS = 1.0


@dataclass(frozen=True)
class _Step:
    """What one off-scene step did to the goal; ``status=None`` leaves the goal ACTIVE."""

    note: str
    outcome: OffSceneOutcome | None = None
    status: GoalStatus | None = None


class NPCBackgroundTicker:
    """Run goal-driven off-scene NPC actions when the game clock advances."""

    def __init__(self, game_state: GameState, memory_manager: MemoryManager | None) -> None:
        self._gs = game_state
        self._memory = memory_manager
        self._resolvers = {
            GoalKind.KILL: self._kill,
            GoalKind.PURSUE: self._pursue,
            GoalKind.ACQUIRE: self._acquire,
            GoalKind.REST: self._rest,
        }

    def tick(self, hours_advanced: float) -> None:
        """Run one off-scene tick across every eligible NPC, in order."""
        if hours_advanced < _MIN_HOURS:
            return
        present = initialised_scene_witnesses(self._gs)
        # A snapshot: an NPC who gains a grudge during this tick acts on it from the next one.
        eligible = [
            (npc, npc.life_goal)
            for npc in self._gs.npcs.values()
            if npc.uuid not in present
            and can_act(npc)
            and is_active(npc.life_goal)
            and npc.life_goal.kind in self._resolvers
        ]
        for actor, goal in eligible:
            # An earlier KILL step may have killed this actor mid-tick.
            if not can_act(actor):
                continue
            step = self._resolvers[goal.kind](actor, goal)
            goal.turns_pursued += 1
            if step.outcome is not None:
                goal.last_outcome = step.outcome
            if step.status is not None:
                goal.status = step.status
            goal.record_progress(f"offscreen wait ({hours_advanced:.1f}h): {step.note}")

    def _target_of(self, goal: Goal) -> NPCCard | None:
        return self._gs.npcs.get(goal.target_uuid) if goal.target_uuid else None

    def _kill(self, actor: NPCCard, goal: Goal) -> _Step:
        """Contest a co-located target, else record a wait.

        Never sets an outcome so the combat vendetta path is unaffected.
        """
        target = self._target_of(goal)
        if target is None or not _share_place(actor, target):
            return _Step("no co-located target")
        contest_roll = roll_skill_contest(ContestType.COMBAT, (actor, target), default_skill=1)
        apply_contest_aftermath(actor, target, contest_roll, self._gs, self._memory, location_id=actor.location_id)
        maybe_complete_kill_goal(actor, target, self._gs)
        return _Step(f"contest vs {target.name}")

    def _pursue(self, actor: NPCCard, goal: Goal) -> _Step:
        """Caught up, still tracking, or quarry dead."""
        quarry = self._target_of(goal)
        if quarry is None:
            return _Step("still tracking the quarry", OffSceneOutcome(kind=OffSceneOutcomeKind.PURSUE_TRACKING_UNKNOWN))
        if is_dead(quarry):
            outcome = OffSceneOutcome(kind=OffSceneOutcomeKind.PURSUE_TARGET_DEAD, detail=quarry.name)
            return _Step(f"pursuit ended ({quarry.name} dead)", outcome, GoalStatus.ABANDONED)
        if _share_place(actor, quarry):
            outcome = OffSceneOutcome(kind=OffSceneOutcomeKind.PURSUE_CAUGHT_UP, detail=quarry.name)
            return _Step(f"caught up with {quarry.name}", outcome)
        outcome = OffSceneOutcome(kind=OffSceneOutcomeKind.PURSUE_TRACKING, detail=quarry.name)
        return _Step(f"still tracking {quarry.name}", outcome)

    def _acquire(self, _actor: NPCCard, goal: Goal) -> _Step:
        """Make headway; secure the objective after enough steps."""
        if goal.turns_pursued + 1 >= _ACQUIRE_TICKS_TO_SECURE:
            outcome = OffSceneOutcome(kind=OffSceneOutcomeKind.ACQUIRE_SECURED, detail=goal.description)
            return _Step(f"secured {goal.description}", outcome, GoalStatus.COMPLETED)
        outcome = OffSceneOutcome(kind=OffSceneOutcomeKind.ACQUIRE_PROGRESS, detail=goal.description)
        return _Step(f"made headway toward {goal.description}", outcome)

    def _rest(self, actor: NPCCard, _goal: Goal) -> _Step:
        """Heal a recoverable status, else log the lull."""
        lowered = actor.physical_status.lower()
        if any(stem in lowered for stem in _RECOVERABLE_STEMS):
            actor.physical_status = "healthy"
            outcome = OffSceneOutcome(kind=OffSceneOutcomeKind.REST_RECOVERED)
            return _Step("rested and recovered", outcome, GoalStatus.COMPLETED)
        return _Step("rested", OffSceneOutcome(kind=OffSceneOutcomeKind.REST_AT_EASE))


def _share_place(actor: NPCCard, target: NPCCard) -> bool:
    return target.location_id is not None and target.location_id == actor.location_id
