"""NPC goal-state predicates and deterministic goal mutations (no LLM).

An NPC carries a long-lived ``life_goal`` and a short-lived ``tactical_goal``;
the active goal is the tactical one when ACTIVE, else the life goal. Tactical
goals come from player aggression (DEFEND) or on-sight promotion of a life
KILL/PURSUE, and expire by TTL or target death.
"""

from __future__ import annotations

import types
from collections.abc import Iterable, Mapping
from uuid import UUID

from cast.npc.common import is_dead
from models.game_state import GameState
from models.goal import Goal, GoalKind, GoalScope, GoalStatus
from models.npc_card import NPCCard
from models.relationship import Relationship, RelationshipKind


def select_active_goal(npc: NPCCard) -> Goal | None:
    """Return the ACTIVE tactical goal, else the ACTIVE life goal, else ``None``."""
    for candidate in (npc.tactical_goal, npc.life_goal):
        if candidate is not None and candidate.status is GoalStatus.ACTIVE:
            return candidate
    return None


def _matches_kill_target(goal: Goal | None, target_uuid: UUID | None) -> bool:
    """True iff ``goal`` is an ACTIVE KILL goal targeting ``target_uuid`` (``None`` = any target)."""
    if goal is None or goal.kind is not GoalKind.KILL:
        return False
    if goal.status is not GoalStatus.ACTIVE:
        return False
    return target_uuid is None or goal.target_uuid == target_uuid


def kill_goals_targeting(actor: NPCCard, target_uuid: UUID | None) -> list[Goal]:
    """Return every ACTIVE KILL goal on actor whose target matches ``target_uuid``.

    Both tiers may target the same victim (on-sight promotion), so both must complete together.
    """
    candidates: tuple[Goal | None, ...] = (actor.tactical_goal, actor.life_goal)
    return [goal for goal in candidates if goal is not None and _matches_kill_target(goal, target_uuid)]


# Turns a tactical goal persists: long enough for an exchange of blows, short enough to retire stale intents.
TACTICAL_TTL = 3

# Life-tier kinds that are mirrored into the tactical slot on sight.
_LIFE_TO_TACTICAL_PROMOTION: Mapping[GoalKind, GoalKind] = types.MappingProxyType(
    {
        GoalKind.KILL: GoalKind.KILL,
        GoalKind.PURSUE: GoalKind.PURSUE,
    },
)


def assign_defend_goals_from_aggression(
    game_state: GameState,
    target_uuids: Iterable[UUID],
    player_action: str,
) -> None:
    """Stamp a tactical DEFEND on every NPC the player just attacked.

    An existing ACTIVE tactical goal (e.g. a promoted KILL) wins over the generic DEFEND.
    """
    player_uuid = game_state.player.uuid
    current_turn = game_state.turn_count
    for uuid in target_uuids:
        npc = game_state.npcs.get(uuid)
        if npc is None:
            continue
        if npc.tactical_goal is not None and npc.tactical_goal.status is GoalStatus.ACTIVE:
            continue
        npc.tactical_goal = Goal(
            scope=GoalScope.TACTICAL,
            kind=GoalKind.DEFEND,
            description="React to the player's hostile action: {0}".format(player_action),
            target_uuid=player_uuid,
            created_on_turn=current_turn,
        )


def _build_tactical_promotion(npc: NPCCard, current_turn: int) -> Goal | None:
    """Return the tactical Goal to promote ``npc.life_goal`` into, or ``None`` if not promotable."""
    life = npc.life_goal
    if life is None or life.status is not GoalStatus.ACTIVE:
        return None
    if npc.tactical_goal is not None and npc.tactical_goal.status is GoalStatus.ACTIVE:
        return None
    tactical_kind = _LIFE_TO_TACTICAL_PROMOTION.get(life.kind)
    if tactical_kind is None:
        return None
    return Goal(
        scope=GoalScope.TACTICAL,
        kind=tactical_kind,
        description="On-sight engagement of life-tier target: {0}".format(life.description),
        target_uuid=life.target_uuid,
        created_on_turn=current_turn,
    )


def _maybe_promote_at(uuid: UUID, game_state: GameState, present: set[UUID]) -> None:
    """Apply :func:`_build_tactical_promotion` to one NPC if their life-goal target shares the scene."""
    npc = game_state.npcs.get(uuid)
    if npc is None or npc.life_goal is None:
        return
    target_uuid = npc.life_goal.target_uuid
    if target_uuid is None or target_uuid not in present:
        return
    promotion = _build_tactical_promotion(npc, game_state.turn_count)
    if promotion is not None:
        npc.tactical_goal = promotion


def promote_life_goals_on_sight(game_state: GameState) -> None:
    """Auto-promote life KILL/PURSUE → tactical when target shares the scene."""
    scene = game_state.current_scene
    if scene is None:
        return
    present: set[UUID] = {snpc.uuid for snpc in scene.npcs_present if snpc.uuid is not None}
    if len(present) < 2:
        return
    for uuid in present:
        _maybe_promote_at(uuid, game_state, present)


def _expiry_reason(goal: Goal, game_state: GameState, current_turn: int, ttl: int) -> str | None:
    """Return a reason if ``goal`` should expire (TTL or dead target), else ``None``.

    Target leaving the scene is deliberately not a trigger, so the NPC can chase.
    """
    if goal.created_on_turn is not None and current_turn - goal.created_on_turn >= ttl:
        return "tactical TTL expired ({0} turns)".format(ttl)
    if not goal.target_uuid:
        return None
    target = game_state.npcs.get(goal.target_uuid)
    if target is not None and is_dead(target):
        return "tactical target dead"
    return None


def tick_tactical_ttl(game_state: GameState, ttl: int = TACTICAL_TTL) -> None:
    """Abandon tactical goals past TTL or whose target is dead, recording the reason."""
    current_turn = game_state.turn_count
    for npc in game_state.npcs.values():
        goal = npc.tactical_goal
        if goal is None or goal.status is not GoalStatus.ACTIVE:
            continue
        reason = _expiry_reason(goal, game_state, current_turn, ttl)
        if reason is None:
            continue
        goal.status = GoalStatus.ABANDONED
        goal.record_progress(reason)


def has_active_tactical_goal(npc: NPCCard) -> bool:
    """True iff ``npc`` is driven by a tactical goal (exempts it from schedule eviction)."""
    active = select_active_goal(npc)
    return active is not None and active.scope is GoalScope.TACTICAL


_BEFRIEND_INTENSITY_THRESHOLD = 2
_WARM_RELATIONSHIP_KINDS = frozenset((RelationshipKind.FRIEND, RelationshipKind.ALLY, RelationshipKind.KIN))


def _relationship_to(npc: NPCCard, target_uuid: UUID) -> Relationship | None:
    """Return ``npc``'s directed relationship to ``target_uuid``, if any."""
    target_key = str(target_uuid)
    for relationship in npc.relationships:
        if relationship.target_uuid == target_key:
            return relationship
    return None


def _is_befriend_satisfied(actor: NPCCard, target: NPCCard) -> bool:
    """Return whether ``actor`` is warm enough toward ``target`` to be friends."""
    relationship = _relationship_to(actor, target.uuid)
    if relationship is None or relationship.kind not in _WARM_RELATIONSHIP_KINDS:
        return False
    return relationship.intensity >= _BEFRIEND_INTENSITY_THRESHOLD


def _living_befriend_target(goal: Goal | None, game_state: GameState) -> NPCCard | None:
    """Return the living target of an active BEFRIEND ``goal``, if any."""
    if goal is None or goal.kind is not GoalKind.BEFRIEND:
        return None
    if goal.status is not GoalStatus.ACTIVE or goal.target_uuid is None:
        return None
    target = game_state.npcs.get(goal.target_uuid)
    if target is None or is_dead(target):
        return None
    return target


def maybe_complete_social_goal(actor: NPCCard, game_state: GameState) -> None:
    """Complete BEFRIEND goals (either tier) once the relationship to their living target is warm enough.

    Each goal is checked against its own ``target_uuid``, not this turn's action target.
    """
    for goal in (actor.tactical_goal, actor.life_goal):
        target = _living_befriend_target(goal, game_state)
        if goal is not None and target is not None and _is_befriend_satisfied(actor, target):
            goal.status = GoalStatus.COMPLETED
            goal.record_progress("relationship reached friend threshold with {0}".format(target.name))
