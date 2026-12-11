"""NPC goal-state predicates and deterministic goal mutations (no LLM).

NPCs may carry up to two goals: a long-lived ``life_goal`` and a
short-lived ``tactical_goal``. Both the Actor prompt and the on-turn
aftermath want "the goal driving this action right now" — that is the
tactical goal when one is active, otherwise the life goal
(:func:`select_active_goal`). Off-scene background ticks read
``life_goal`` directly, because tactical goals are intentionally too
ephemeral for the between-scene cadence.

Tactical goals have three sources:

1. **Player aggression** — :func:`assign_defend_goals_from_aggression`
   stamps a ``DEFEND`` goal on every NPC the player attacks.
2. **Life-on-sight promotion** — :func:`promote_life_goals_on_sight`
   mirrors an active life-tier ``KILL`` / ``PURSUE`` into the tactical
   slot when the target shares the scene (a same-turn kill flips both
   tiers via :func:`cast.npc_goal_resolution.maybe_complete_kill_goal`).
3. **TTL expiry** — :func:`tick_tactical_ttl` abandons tactical goals
   older than ``ttl`` turns or whose target died.

Social goals (BEFRIEND) complete via :func:`maybe_complete_social_goal`
once the directed relationship reaches the friend threshold.
"""

from __future__ import annotations

import types
from collections.abc import Iterable, Mapping
from uuid import UUID

from models.game_state import GameState
from models.goal import Goal, GoalKind, GoalScope, GoalStatus
from models.npc_card import NPCCard
from models.relationship import Relationship, RelationshipKind


def select_active_goal(npc: NPCCard) -> Goal | None:
    """Return the goal an NPC is currently pursuing, or ``None``.

    Tactical takes precedence over life when both are ACTIVE; either
    tier alone is returned if it is the only one ACTIVE. Returns
    ``None`` when neither tier has an ACTIVE goal.
    """
    for candidate in (npc.tactical_goal, npc.life_goal):
        if candidate is not None and candidate.status is GoalStatus.ACTIVE:
            return candidate
    return None


def _matches_kill_target(goal: Goal | None, target_uuid: UUID | None) -> bool:
    """True iff ``goal`` is an ACTIVE KILL goal targeting ``target_uuid``.

    A ``None`` ``target_uuid`` means "any target" — used by callers that
    only care that the actor wants to kill *somebody*, not who.
    """
    if goal is None or goal.kind is not GoalKind.KILL:
        return False
    if goal.status is not GoalStatus.ACTIVE:
        return False
    return target_uuid is None or goal.target_uuid == target_uuid


def kill_goals_targeting(actor: NPCCard, target_uuid: UUID | None) -> list[Goal]:
    """Return every ACTIVE KILL goal on actor whose target matches ``target_uuid``.

    A vengeful NPC may carry both a life-tier KILL and a tactical-tier
    KILL targeting the same victim (the tactical tier is auto-promoted
    from the life tier on sight). When the target dies, both must flip
    to COMPLETED so neither tier keeps ticking.
    """
    candidates: tuple[Goal | None, ...] = (actor.tactical_goal, actor.life_goal)
    return [goal for goal in candidates if goal is not None and _matches_kill_target(goal, target_uuid)]


# How many turns a tactical goal is allowed to persist before expiry.
# Three is enough for "DEFEND while the player is still in scene
# trading blows" but short enough to retire stale intents the moment
# the situation moves on (player flees, scene changes).
TACTICAL_TTL = 3
_DEAD_STATUS = "dead"

# Tactical kinds that should mirror a life-tier KILL/PURSUE on sight.
# Mapping is one-to-one because the tactical kind shares the dice path
# of the life-tier kind it mirrors. ``MappingProxyType`` keeps the
# constant immutable, satisfying WPS407 without a private wrapper.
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

    Skips any NPC that already carries an ACTIVE tactical goal — the
    existing intent (e.g. a tactical KILL promoted from a life-tier
    vendetta) wins over a generic DEFEND so we don't downgrade
    Brutus-on-Marcus into a defensive twitch.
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
    """Return the tactical Goal to promote ``npc.life_goal`` into, or ``None``.

    ``None`` when the life goal is missing/closed, when the NPC
    already carries an ACTIVE tactical goal, or when the life kind is
    not in :data:`_LIFE_TO_TACTICAL_PROMOTION`. The four early returns
    keep the caller (``promote_life_goals_on_sight``) a tight scene
    walk.
    """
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
    """Auto-promote life KILL/PURSUE → tactical when target shares the scene.

    Called from :class:`PlanExecutor` after a scene is materialised so
    the on-turn Actor pass sees a tactical intent the same turn the
    avenger lays eyes on their mark.
    """
    scene = game_state.current_scene
    if scene is None:
        return
    present: set[UUID] = {snpc.uuid for snpc in scene.npcs_present if snpc.uuid is not None}
    if len(present) < 2:
        return
    for uuid in present:
        _maybe_promote_at(uuid, game_state, present)


def _expiry_reason(goal: Goal, game_state: GameState, current_turn: int, ttl: int) -> str | None:
    """Return a short reason if ``goal`` should expire, ``None`` to keep it alive.

    Two expiry conditions: TTL exceeded, or the target UUID resolves to
    a dead NPC. Target-out-of-scene is intentionally not a trigger —
    tactical goals should outlive a one-turn movement away so the NPC
    has a chance to chase.
    """
    if goal.created_on_turn is not None and current_turn - goal.created_on_turn >= ttl:
        return "tactical TTL expired ({0} turns)".format(ttl)
    if not goal.target_uuid:
        return None
    target = game_state.npcs.get(goal.target_uuid)
    if target is not None and (target.physical_status or "").lower() == _DEAD_STATUS:
        return "tactical target dead"
    return None


def tick_tactical_ttl(game_state: GameState, ttl: int = TACTICAL_TTL) -> None:
    """Expire tactical goals past TTL or whose target is dead.

    Called once per turn after :class:`NPCTicker.tick`. An expired goal
    flips to ABANDONED and a one-line reason lands in ``progress_notes``
    so a later Actor pass sees why the intent died.
    """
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
    """True iff ``npc`` is currently driven by a tactical goal.

    Used by :class:`NPCTicker` to skip schedule eviction on NPCs that
    are mid-reaction — a guard who just took a swing at the player is
    not going to wander off to the barracks because the in-game clock
    rolled past sundown.
    """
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
    if target is None or (target.physical_status or "").lower() == _DEAD_STATUS:
        return None
    return target


def maybe_complete_social_goal(actor: NPCCard, game_state: GameState) -> None:
    """Complete supported social goals whose deterministic predicate is met.

    BEFRIEND completes when the actor's directed relationship to the goal
    target is FRIEND, ALLY, or KIN with intensity at least +2. Each goal is
    checked against its own ``target_uuid`` rather than this turn's action
    target, and a dead target never completes the goal. Both goal tiers are
    inspected, matching KILL completion semantics.
    """
    for goal in (actor.tactical_goal, actor.life_goal):
        target = _living_befriend_target(goal, game_state)
        if goal is not None and target is not None and _is_befriend_satisfied(actor, target):
            goal.status = GoalStatus.COMPLETED
            goal.record_progress("relationship reached friend threshold with {0}".format(target.name))
