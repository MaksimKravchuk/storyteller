"""Phase 2 · Mode B · InSceneTurn: the player acts inside a scene whose stage and cast are already set.

No Scene Builder and no NPC Generator run here. Objects react through the
World Reactor, addressed NPCs answer through their Actors, and every other NPC
on stage takes its own autonomous turn, witnessing the player and the world.
"""

from __future__ import annotations

import asyncio
from uuid import UUID

from cast.director import reflect, witness
from cast.director.context import TURN_COUNTING_ACTIONS
from cast.director.stage import Stage, Turn
from cast.director.world_effects import apply_world_effects
from cast.npc import combat, goal_resolution, hostility
from cast.npc import common as npc_common
from cast.npc import goals as npc_goals
from cast.npc.dice import NPCAction
from cast.performers.narrator_labels import get_narrator_labels
from cast.performers.world_reactor import scene_hint
from cast.scene import log as scene_log
from cast.scene.schedule import is_on_shift
from cast.schemas import plan_access
from cast.schemas.turn_outputs import NPCTurnEntry, WaitContext
from models.inventory import accessible, visible
from timeline.time_costs import BASE_ACTION_COSTS

_WAIT_EVENT_LOOKAHEAD_HOURS = 4.0


async def play_in_scene(stage: Stage, turn: Turn) -> None:
    """Resolve the player's action, then the bystanders' turns and the schedule tick."""
    plan = turn.plan
    raw_outputs = turn.raw_outputs
    # Logged first, so NPCs reacting this turn read the action ahead of their own reactions.
    scene_log.append_player_action(
        stage.game_state,
        plan.action_type,
        turn.observed_action,
        is_aggressive=plan_access.is_aggressive(plan),
    )
    if plan.action_type == "WAIT":
        raw_outputs.wait = True
        raw_outputs.wait_reason = plan.wait_reason
    else:
        await _act_on_targets(stage, turn)
    npc_goals.promote_life_goals_on_sight(stage.game_state)
    await _resolve_npc_turns(stage, turn)
    stage.npc_ticker.tick(raw_outputs, shift_start_since=turn.time_of_day_before)
    # After the ticker, so NPCs it just evicted count as gone for tactical-goal expiry.
    npc_goals.tick_tactical_ttl(stage.game_state)
    if plan.action_type == "WAIT":
        # Chronicle before narration so the ambient threads are this turn's.
        await reflect.chronicle(stage, turn)
        raw_outputs.wait_context = _build_wait_context(stage, turn)


async def _act_on_targets(stage: Stage, turn: Turn) -> None:
    """Resolve the action against objects (World Reactor / examination) and addressed NPCs (Actors)."""
    plan = turn.plan
    targets = plan_access.targets(plan)
    # A resident called out by name may join; in-scene turns never generate strangers.
    stage.dialogue.ensure_targets_in_scene(targets, allow_strangers=False)
    if plan.action_type == "EXAMINE":
        turn.raw_outputs.item_examination = await _examine(
            stage, _object_targets(stage, targets), turn.selected_item_id
        )
    elif plan.action_type == "INTERACT":
        await react_to_objects(stage, turn, targets)
    addressed = stage.dialogue.targets_match_scene_npcs(targets) or "actor" in plan.delegate_to
    if addressed or plan.action_type == "TALK":
        await _address_npcs(stage, turn, targets)


async def _examine(stage: Stage, objects: list[str], selected_item_id: str | None) -> list[str]:
    """Describe examined items through the Item Generator, concurrently."""
    gs = stage.game_state
    context = {"mode": "examine", "game_state": gs, "context_hint": scene_hint(gs)}
    known = [entry for _, entry in accessible(gs.player.inventory)]
    if gs.current_scene:
        for entry in visible(gs.world_state.ground.get(gs.current_scene.location_id, []), carried=False):
            if selected_item_id == str(entry.uuid):
                return [entry.summary]
            known.append(entry)

    async def examine(name: str) -> str:
        for entry in known:
            if entry.name.casefold() == name.casefold():
                return entry.summary
        return await stage.cast.item_generator.execute(input_data=name, context=context)

    return await asyncio.gather(*(examine(name) for name in objects))


def _object_targets(stage: Stage, targets: list[str]) -> list[str]:
    """Even a role without an NPC card belongs to a person."""
    npc_targets = npc_common.known_npc_targets(targets, stage.game_state)
    return [target for target in targets if target not in npc_targets]


async def react_to_objects(stage: Stage, turn: Turn, targets: list[str]) -> None:
    """Resolve a physical INTERACT on pure objects; an aggressive one that changed something alarms guards."""
    objects = _object_targets(stage, targets)
    effects = await apply_world_effects(stage, objects, turn.player_action)
    turn.raw_outputs.object_interactions = [effect.narration for effect in effects if effect.narration]
    if plan_access.is_aggressive(turn.plan):
        location_id = _scene_location(stage)
        smashed = [
            witness.build_object_smash_witness(target, effect.delta, turn.observed_action, location_id)
            for target, effect in zip(objects, effects, strict=False)
            if effect.delta
        ]
        if smashed:
            witness.publish_witnesses(stage.game_state, turn.raw_outputs, smashed)


async def _address_npcs(stage: Stage, turn: Turn, targets: list[str]) -> None:
    """Run dialogue with the addressed NPCs, then retaliation checks.

    Aggressive turns bump ``hostility_level`` before dialogue. NPCs already engaged by a combat
    contest skip retaliation unless their hostility crossed the threshold (then they must counter).
    """
    is_aggressive = plan_access.is_aggressive(turn.plan)
    mood_snapshot = {uuid: npc.current_mood for uuid, npc in stage.game_state.npcs.items()}
    provoked: set[UUID] = _register_aggression(stage, turn, targets) if is_aggressive else set()
    turn.raw_outputs.dialogue, combat_engaged = await stage.dialogue.handle_dialogue(
        turn.observed_action,
        targets,
        is_aggressive=is_aggressive,
        contest=plan_access.contest(turn.plan),
        inspection=turn.plan.inspection,
    )
    retaliations = await stage.retaliation.check_retaliation(
        mood_snapshot,
        skip_uuids=combat_engaged - provoked,
        force_uuids=provoked,
    )
    if retaliations:
        await stage.dialogue.summarize_retaliations(retaliations, turn.observed_action)
        turn.raw_outputs.dialogue.extend(retaliations)


def _register_aggression(stage: Stage, turn: Turn, targets: list[str]) -> set[UUID]:
    """Raise target hostility and broadcast the attack; return threshold-crossers, who also get a DEFEND goal."""
    gs = stage.game_state
    provoked = hostility.apply_aggressive_turn(gs, targets, turn.observed_action)
    if targets:
        location_id = _scene_location(stage)
        attacks = [witness.build_npc_attack_witness(name, turn.observed_action, location_id) for name in targets]
        witness.publish_witnesses(gs, turn.raw_outputs, attacks)
        npc_goals.assign_defend_goals_from_aggression(gs, provoked, turn.observed_action)
    return provoked


def _scene_location(stage: Stage) -> UUID | None:
    scene = stage.game_state.current_scene
    return scene.location_id if scene else None


async def _resolve_npc_turns(stage: Stage, turn: Turn) -> None:
    """Let every NPC on stage act for itself on turn-counting or aggressive actions.

    Aggressive turns bypass the ``TURN_COUNTING_ACTIONS`` gate: the router sometimes
    labels a punch ``OTHER``, and bystanders must react to visible violence regardless.
    """
    is_aggressive = plan_access.is_aggressive(turn.plan)
    if turn.plan.action_type not in TURN_COUNTING_ACTIONS and not is_aggressive:
        return
    npc_actions = await stage.npc_turns.resolve_npc_turns(
        turn.observed_action,
        witnessed_events=turn.raw_outputs.witnessed_events,
        is_aggressive=is_aggressive,
        player_action_type=turn.plan.action_type,
    )
    for action in npc_actions:
        observer = stage.game_state.npcs.get(action.npc_uuid)
        if observer:
            witness.record_item_observations(stage.memory_manager, stage.game_state, observer, "")
    resolved = goal_resolution.resolve_actions_aftermath(npc_actions, stage.game_state, stage.memory_manager)
    turn.raw_outputs.npc_turns = [
        NPCTurnEntry(
            npc_uuid=action.npc_uuid,
            npc_name=action.npc_name,
            action=_narrated_action(stage, action, event),
            action_type=action.action_type,
        )
        for action, event in resolved
    ]


def _narrated_action(stage: Stage, action: NPCAction, event: combat.CombatEvent | None) -> str:
    """The Actor describes the attempt. Only the committed roll can establish a wound or death."""
    if event is None or event.kind is not combat.OutcomeKind.PHYSICAL:
        return action.action_description
    labels = get_narrator_labels(stage.language)
    target = event.target.label_for_player(stage.game_state, event.target.occupation or labels.unknown_someone)
    template = labels.lethal_attack if event.new_value == npc_common.STATUS_DEAD else labels.wounding_attack
    return f"{action.action_description} {template.format(target)}"


def _build_wait_context(stage: Stage, turn: Turn) -> WaitContext:
    """Collect the living-world motion the Narrator renders on a WAIT turn.

    Open threads that touch this place, NPCs on shift here, and events that just completed or are about to.
    """
    gs = stage.game_state
    location_id = gs.player.location_id
    location = gs.locations.get(location_id) if location_id else None
    present = [gs.npcs[uid] for uid in location.npcs_present if uid in gs.npcs] if location else []
    imminent = [
        event
        for event in stage.event_manager.get_pending_events()
        if event.location_id == location_id and event.completes_at <= gs.game_clock + _WAIT_EVENT_LOOKAHEAD_HOURS
    ]
    return WaitContext(
        active_threads=[
            thread
            for thread in gs.world_state.threads
            if thread.status == "open" and location_id in thread.involved_locations
        ],
        on_shift_npcs=[
            npc.label_for_player(gs, npc.occupation or "resident")
            for npc in present
            if npc_common.can_act(npc) and is_on_shift(npc.occupation, gs.game_time)
        ],
        imminent_events=[event.on_complete_description or event.name for event in [*turn.completed_events, *imminent]],
        hours_waited=BASE_ACTION_COSTS["WAIT"],
    )
