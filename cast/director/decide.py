"""Phase 1 · Decide: one parallel round trip to classify the action, then a deterministic time tick.

Moderation, routing and the anachronism classifier run together; a moderation
rejection wins over everything and leaves the game state untouched. The time
tick that follows makes no LLM call and never awaits.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from cast.director import routing
from cast.director import stage as stage_mod
from cast.npc import known_npcs, social_events
from cast.performers import anachronism
from cast.scene import place as scene_place
from cast.schemas import action_plan, plan_access, turn_outputs
from llm import turn_event_logger, turn_stream
from models.game_state import GameState

Stage = stage_mod.Stage
Turn = stage_mod.Turn
AnachronismAssessment = anachronism.AnachronismAssessment

ModerateInput = Callable[[str], Awaitable[None]]

_DEFAULT_CLARIFICATION = "Could you be more specific about what you want to do?"

# Canned intent for the engine-authored opening turn, which never routes through the LLM.
_OPENING_SCENE_INTENT = "Survey and describe the opening scene."


def build_opening_plan() -> action_plan.ExplorePlan:
    """Return the fixed no-target EXPLORE plan for the synthetic opening turn.

    Bypasses the router; it always enters a scene, so no Actor sees the synthetic prompt.
    """
    return action_plan.ExplorePlan(intent=_OPENING_SCENE_INTENT)


async def decide(
    stage: Stage,
    player_action: str,
    *,
    is_opening: bool = False,
    moderate: ModerateInput | None = None,
) -> Turn | str:
    """Classify ``player_action`` and tick the clock; return the turn, or a clarification question.

    A clarification is saved for the follow-up and returned before the clock or scene changes.
    """
    gs = stage.game_state
    plan, assessment = await _classify(stage, player_action, is_opening, moderate)
    if isinstance(plan, action_plan.ClarificationRequest):
        stage.router.save_pending_clarification(player_action, plan)
        return plan.question or _DEFAULT_CLARIFICATION

    gs.pending_clarification = None
    await turn_stream.emit_stage("acting")
    known_npcs.mark_player_text_introductions(player_action, gs)
    turn = Turn(
        plan=plan,
        player_action=player_action,
        is_scene_entry=False,
        raw_outputs=turn_outputs.TurnOutputs(intent=plan.intent),
        anachronism=assessment,
        is_opening=is_opening,
        time_of_day_before=gs.game_time,
    )
    tick_time(stage, turn)
    turn.is_scene_entry = is_scene_entry_turn(plan, gs, is_opening=is_opening)
    return turn


def tick_time(stage: Stage, turn: Turn) -> None:
    """Advance the clock, live the off-scene world, and resolve the events that completed (sync, no LLM)."""
    gs = stage.game_state
    clock_before = gs.game_clock
    completed, hours_advanced = stage.events.advance_and_resolve(turn.plan.action_type, turn.plan.time_cost_override)
    turn_event_logger.record_turn_event(
        "clock_advance",
        {
            "action_type": turn.plan.action_type,
            "hours": hours_advanced,
            "clock_before": clock_before,
            "clock_after": gs.game_clock,
            "completed_events": [event.name for event in completed],
        },
        agent_name="Director",
    )
    stage.background_ticker.tick(hours_advanced)
    _resolve_completed_events(stage, turn, completed)


def _resolve_completed_events(stage: Stage, turn: Turn, completed: list[Any]) -> None:
    """Apply local events' social effects (and show them to the Narrator); remote ones become memories."""
    local_events, remote_events = stage.events.partition_events(completed)
    if local_events:
        social_events.process_social_effects(local_events, stage.game_state, stage.memory_manager)
        turn.raw_outputs.completed_events = [event.on_complete_description or event.name for event in local_events]
    if remote_events:
        stage.events.process_remote_events(remote_events)
    turn.completed_events = completed


def is_scene_entry_turn(plan: Any, game_state: GameState, *, is_opening: bool) -> bool:
    """Return True when the turn opens a new scene rather than playing on in the current one.

    A MOVE whose targets are all NPCs already here ("walk to the guard") stays in the scene.
    """
    if is_opening or game_state.current_scene is None or plan.action_type == "SLEEP":
        return True
    if plan.action_type != "MOVE":
        return False
    targets = plan_access.targets(plan)
    return not (targets and scene_place.all_targets_in_scene(targets, game_state))


async def _classify(
    stage: Stage,
    player_action: str,
    is_opening: bool,
    moderate: ModerateInput | None,
) -> tuple[routing.RouteResult, AnachronismAssessment | None]:
    """Return the plan and the anachronism assessment; raise if moderation rejects the action."""
    if is_opening:
        return build_opening_plan(), None
    forced = routing.forced_wait_plan(stage.game_state.player.physical_status, player_action, stage.language)
    if forced is not None:
        await _moderate(moderate, player_action)
        return forced, None
    moderation, routed, assessment = await asyncio.gather(
        _moderate(moderate, player_action),
        stage.router.route_action(player_action),
        _assess(stage, player_action),
        return_exceptions=True,
    )
    # Moderation first: a rejection discards whatever the router or classifier produced.
    if isinstance(moderation, BaseException):
        raise moderation
    if isinstance(routed, BaseException):
        raise routed
    if isinstance(assessment, BaseException):
        raise assessment
    return routed, assessment


async def _moderate(moderate: ModerateInput | None, player_action: str) -> None:
    if moderate is not None:
        await moderate(player_action)


async def _assess(stage: Stage, player_action: str) -> AnachronismAssessment | None:
    """Classify only for a player from another era; failures degrade to ``None`` inside ``assess``."""
    classifier = stage.cast.anachronism_classifier
    gs = stage.game_state
    if classifier is None or not gs.player.origin_era.strip():
        return None
    return await anachronism.assess(classifier, gs, player_action)
