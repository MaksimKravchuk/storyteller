"""NPC goal-state predicates and deterministic goal mutations (no LLM).

An NPC carries a long-lived ``life_goal`` and a short-lived ``tactical_goal``;
the active goal is the tactical one when ACTIVE, else the life goal. Tactical
goals come from player aggression (DEFEND) or on-sight promotion of a life
KILL/PURSUE, and expire by TTL or target death.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TypeGuard
from uuid import UUID

from cast.scene.wait_detection import is_dead
from models.game_state import GameState
from models.goal import Goal, GoalKind, GoalScope, GoalStatus
from models.npc_card import NPCCard
from models.relationship import RelationshipKind

# Turns a tactical goal persists: long enough for an exchange of blows, short enough to retire stale intents.
TACTICAL_TTL = 3

# Life-tier kinds that are mirrored into the tactical slot on sight.
_PROMOTED_ON_SIGHT = frozenset((GoalKind.KILL, GoalKind.PURSUE))

WARM_RELATIONSHIP_KINDS = frozenset((RelationshipKind.FRIEND, RelationshipKind.ALLY, RelationshipKind.KIN))
_BEFRIEND_INTENSITY_THRESHOLD = 2


def is_active(goal: Goal | None) -> TypeGuard[Goal]:
    """Return True for a goal that exists and is still being pursued."""
    return goal is not None and goal.status is GoalStatus.ACTIVE


def select_active_goal(npc: NPCCard) -> Goal | None:
    """Return the ACTIVE tactical goal, else the ACTIVE life goal, else ``None``."""
    return next((goal for goal in (npc.tactical_goal, npc.life_goal) if is_active(goal)), None)


def has_active_tactical_goal(npc: NPCCard) -> bool:
    """True iff ``npc`` is driven by a tactical goal (exempts it from schedule eviction)."""
    return is_active(npc.tactical_goal)


def assign_defend_goals_from_aggression(
    game_state: GameState,
    target_uuids: Iterable[UUID],
    player_action: str,
) -> None:
    """Stamp a tactical DEFEND on every NPC the player just attacked.

    An existing ACTIVE tactical goal (e.g. a promoted KILL) wins over the generic DEFEND.
    """
    for uuid in target_uuids:
        npc = game_state.npcs.get(uuid)
        if npc is None or is_active(npc.tactical_goal):
            continue
        npc.tactical_goal = Goal(
            scope=GoalScope.TACTICAL,
            kind=GoalKind.DEFEND,
            description=f"React to the player's hostile action: {player_action}",
            target_uuid=game_state.player.uuid,
            created_on_turn=game_state.turn_count,
        )


def promote_life_goals_on_sight(game_state: GameState) -> None:
    """Mirror a life KILL/PURSUE into a free tactical slot when its target shares the scene."""
    scene = game_state.current_scene
    if scene is None:
        return
    present = {snpc.uuid for snpc in scene.npcs_present if snpc.uuid is not None}
    if len(present) < 2:
        return
    for uuid in present:
        npc = game_state.npcs.get(uuid)
        if npc is None or is_active(npc.tactical_goal):
            continue
        life = npc.life_goal
        if is_active(life) and life.kind in _PROMOTED_ON_SIGHT and life.target_uuid in present:
            npc.tactical_goal = Goal(
                scope=GoalScope.TACTICAL,
                kind=life.kind,
                description=f"On-sight engagement of life-tier target: {life.description}",
                target_uuid=life.target_uuid,
                created_on_turn=game_state.turn_count,
            )


def tick_tactical_ttl(game_state: GameState) -> None:
    """Abandon tactical goals past TTL or whose target is dead, recording the reason.

    Target leaving the scene is deliberately not a trigger, so the NPC can chase.
    """
    for npc in game_state.npcs.values():
        goal = npc.tactical_goal
        if not is_active(goal):
            continue
        target = game_state.npcs.get(goal.target_uuid) if goal.target_uuid else None
        if goal.created_on_turn is not None and game_state.turn_count - goal.created_on_turn >= TACTICAL_TTL:
            reason = f"tactical TTL expired ({TACTICAL_TTL} turns)"
        elif target is not None and is_dead(target):
            reason = "tactical target dead"
        else:
            continue
        goal.status = GoalStatus.ABANDONED
        goal.record_progress(reason)


def maybe_complete_social_goal(actor: NPCCard, game_state: GameState) -> None:
    """Complete BEFRIEND goals (either tier) once the relationship to their living target is warm enough.

    Each goal is checked against its own ``target_uuid``, not this turn's action target.
    """
    for goal in (actor.tactical_goal, actor.life_goal):
        if not is_active(goal) or goal.kind is not GoalKind.BEFRIEND or goal.target_uuid is None:
            continue
        target = game_state.npcs.get(goal.target_uuid)
        if target is None or is_dead(target):
            continue
        bond = next((rel for rel in actor.relationships if rel.target_uuid == str(target.uuid)), None)
        if (
            bond is not None
            and bond.kind in WARM_RELATIONSHIP_KINDS
            and bond.intensity >= _BEFRIEND_INTENSITY_THRESHOLD
        ):
            goal.status = GoalStatus.COMPLETED
            goal.record_progress(f"relationship reached friend threshold with {target.name}")
