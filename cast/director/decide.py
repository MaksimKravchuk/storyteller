"""Phase 1 · Decide: one parallel round trip to classify the action, then a deterministic time tick.

Moderation, routing and the anachronism classifier run together; a moderation
rejection wins over everything and leaves the game state untouched. The time
tick that follows makes no LLM call and never awaits.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from cast.director import routing
from cast.director.events import build_memory_event
from cast.director.stage import Stage, Turn
from cast.npc import known_npcs, social_events
from cast.performers import anachronism
from cast.scene.place import all_targets_in_scene
from cast.schemas import plan_access
from cast.schemas.action_plan import ActionPlan, ClarificationRequest, ExplorePlan, InteractPlan, MovePlan, TalkPlan
from cast.schemas.responses import AnachronismAssessment
from cast.schemas.turn_outputs import TurnOutputs
from llm import turn_event_logger, turn_stream
from models.game_state import GameState
from timeline.time_costs import resolve_time_cost

ModerateInput = Callable[[str], Awaitable[None]]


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
    if isinstance(plan, ClarificationRequest):
        stage.router.save_pending_clarification(player_action, plan)
        return plan.question or "Could you be more specific about what you want to do?"

    gs.pending_clarification = None
    await turn_stream.emit_stage("acting")
    known_npcs.mark_player_text_introductions(player_action, gs)
    turn = Turn(
        plan=plan,
        player_action=player_action,
        is_scene_entry=False,
        raw_outputs=TurnOutputs(intent=plan.intent),
        anachronism=assessment,
        time_of_day_before=gs.game_time,
    )
    _resolve_departure(turn, gs)
    tick_time(stage, turn)
    # After the tick: the off-scene world it lived may have changed who is here.
    turn.is_scene_entry = is_scene_entry_turn(turn.plan, gs, is_opening=is_opening)
    return turn


async def _classify(
    stage: Stage,
    player_action: str,
    is_opening: bool,
    moderate: ModerateInput | None,
) -> tuple[routing.RouteResult, AnachronismAssessment | None]:
    """Return the plan and the anachronism assessment; raise if moderation rejects the action."""
    if is_opening:
        # The opening action is engine-authored: a fixed plan, and no Actor ever sees the prompt.
        return ExplorePlan(intent="Survey and describe the opening scene."), None
    gs = stage.game_state
    forced = routing.forced_wait_plan(gs.player.physical_status, player_action, stage.language)
    if forced is not None:
        await _moderate(moderate, player_action)
        return forced, None
    moderation, routed, assessment = await asyncio.gather(
        _moderate(moderate, player_action),
        stage.router.route_action(player_action),
        anachronism.assess(stage.cast.anachronism_classifier, gs, player_action),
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


def _resolve_departure(turn: Turn, gs: GameState) -> None:
    """Keep local interaction targets separate from the destination of a combined move."""
    plan = turn.plan
    if (
        isinstance(plan, (TalkPlan, InteractPlan))
        and plan.depart_to
        and plan.depart_to.strip()
        and not plan.contest
        and not plan.is_aggressive
    ):
        if isinstance(plan, InteractPlan) and gs.current_scene is not None:
            turn.departure_targets = plan.targets
        turn.plan = MovePlan(
            intent=plan.intent, direction=plan.depart_to.strip(), time_cost_override=plan.time_cost_override
        )
    elif isinstance(plan, MovePlan) and not plan.is_aggressive and "scene_builder" in plan.delegate_to and plan.targets:
        # Keep absent targets (travel *to* someone), drop incidental locals on a scene change.
        turn.plan = plan.model_copy(update={"targets": [t for t in plan.targets if not all_targets_in_scene([t], gs)]})


async def _moderate(moderate: ModerateInput | None, player_action: str) -> None:
    if moderate is not None:
        await moderate(player_action)


def tick_time(stage: Stage, turn: Turn) -> None:
    """Advance the clock, live the off-scene world, and resolve the events that completed (sync, no LLM).

    Local events take social effect and reach the Narrator; remote ones become memories.
    """
    gs = stage.game_state
    clock_before = gs.game_clock
    hours = resolve_time_cost(turn.plan.action_type, turn.plan.time_cost_override)
    completed = stage.event_manager.advance_time(hours)
    turn.completed_events = completed
    turn_event_logger.record_turn_event(
        "clock_advance",
        {
            "action_type": turn.plan.action_type,
            "hours": hours,
            "clock_before": clock_before,
            "clock_after": gs.game_clock,
            "completed_events": [event.name for event in completed],
        },
        agent_name="Director",
    )
    stage.background_ticker.tick(hours)
    local = [event for event in completed if event.location_id == gs.player.location_id]
    remote = [event for event in completed if event.location_id != gs.player.location_id]
    social_events.process_social_effects(local, gs, stage.memory_manager)
    turn.raw_outputs.completed_events = [event.on_complete_description or event.name for event in local]
    social_events.process_remote_event_memories(
        remote, gs, stage.memory_manager, lambda event: build_memory_event(event, gs)
    )


def is_scene_entry_turn(plan: ActionPlan, game_state: GameState, *, is_opening: bool) -> bool:
    """Return True when the turn opens a new scene rather than playing on in the current one.

    A MOVE whose targets are all NPCs already here ("walk to the guard") stays in the scene.
    """
    if is_opening or game_state.current_scene is None or plan.action_type == "SLEEP":
        return True
    if plan.action_type != "MOVE":
        return False
    targets = plan_access.targets(plan)
    return not (targets and all_targets_in_scene(targets, game_state))
