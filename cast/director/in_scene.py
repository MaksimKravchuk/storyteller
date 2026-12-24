"""Phase 2 · Mode B · InSceneTurn: the player acts inside a scene whose stage and cast are already set.

No Scene Builder and no NPC Generator run here. Objects react through the
World Reactor, addressed NPCs answer through their Actors, and every other NPC
on stage takes its own autonomous turn, witnessing the player and the world.
"""

from __future__ import annotations

import asyncio
from uuid import UUID

from cast.director import (
    context as director_context,
)
from cast.director import (
    reflect,
    wait_context,
    world_effects,
)
from cast.director import (
    witness as director_witness,
)
from cast.director.stage import Stage, Turn
from cast.npc import combat, dice, goal_resolution, hostility
from cast.npc import common as npc_common
from cast.npc import goals as tactical_mod
from cast.performers import narrator_labels
from cast.performers.world_reactor import scene_hint
from cast.scene import log as scene_log
from cast.schemas import plan_access, turn_outputs

_WAIT = "WAIT"


async def play_in_scene(stage: Stage, turn: Turn) -> None:
    """Resolve the player's action, then the bystanders' turns and the schedule tick."""
    plan = turn.plan
    raw_outputs = turn.raw_outputs
    # Logged first, so NPCs reacting this turn read the action ahead of their own reactions.
    scene_log.append_player_action(
        stage.game_state,
        plan.action_type,
        turn.player_action,
        is_aggressive=plan_access.is_aggressive(plan),
    )
    if plan.action_type == _WAIT:
        raw_outputs.wait = True
        raw_outputs.wait_reason = getattr(plan, "wait_reason", None)
    else:
        await _act_on_targets(stage, turn)
    tactical_mod.promote_life_goals_on_sight(stage.game_state)
    await _resolve_npc_turns(stage, turn)
    stage.npc_ticker.tick(raw_outputs, shift_start_since=turn.time_of_day_before)
    # After the ticker, so NPCs it just evicted count as gone for tactical-goal expiry.
    tactical_mod.tick_tactical_ttl(stage.game_state)
    if plan.action_type == _WAIT:
        # Chronicle before narration so the ambient threads are this turn's.
        await reflect.chronicle(stage, turn)
        raw_outputs.wait_context = wait_context.build_wait_context(stage, turn)


async def _act_on_targets(stage: Stage, turn: Turn) -> None:
    """Resolve the action against objects (World Reactor / examination) and addressed NPCs (Actors)."""
    plan = turn.plan
    targets = plan_access.targets(plan)
    # A resident called out by name may join; in-scene turns never generate strangers.
    stage.dialogue.ensure_targets_in_scene(targets, allow_strangers=False)
    object_targets = _object_targets(stage, targets)
    if plan.action_type == "EXAMINE":
        turn.raw_outputs.item_examination = await _examine(stage, object_targets)
    elif plan.action_type == "INTERACT":
        await _react_world(stage, turn, object_targets)
    addressed = stage.dialogue.targets_match_scene_npcs(targets) or "actor" in plan_access.delegate_to(plan)
    if addressed or plan.action_type == "TALK":
        await _address_npcs(stage, turn, targets)


def _object_targets(stage: Stage, targets: list[str]) -> list[str]:
    """Return targets that match neither an NPC name, occupation nor a scene role.

    So ``"guard"`` matching a SceneNPC role without an ``NPCCard`` never reaches the object handlers.
    """
    npc_matches = {target.lower() for target in npc_common.known_npc_targets(targets, stage.game_state)}
    return [target for target in targets if target.lower() not in npc_matches]


async def _examine(stage: Stage, object_targets: list[str]) -> list[str]:
    """Describe examined items through the Item Generator, concurrently."""
    item_generator = stage.cast.item_generator
    if not object_targets or not item_generator:
        return []
    gs = stage.game_state
    context = {"mode": "examine", "game_state": gs, "context_hint": scene_hint(gs)}
    examinations = [item_generator.execute(input_data=name, context=context) for name in object_targets]
    return list(await asyncio.gather(*examinations))


async def _react_world(stage: Stage, turn: Turn, object_targets: list[str]) -> None:
    """Resolve a physical INTERACT on pure objects; an aggressive one that changed something alarms guards."""
    effect = await world_effects.apply_world_effects(stage, object_targets, turn.player_action)
    if effect.narrations:
        turn.raw_outputs.object_interactions = effect.narrations
    if plan_access.is_aggressive(turn.plan) and any(effect.deltas):
        director_witness.publish_witnesses(
            stage.game_state,
            turn.raw_outputs,
            lambda location_id: [
                director_witness.build_object_smash_witness(target, delta, turn.player_action, location_id)
                for target, delta in zip(object_targets, effect.deltas, strict=False)
                if delta
            ],
        )


async def _address_npcs(stage: Stage, turn: Turn, targets: list[str]) -> None:
    """Run dialogue with the addressed NPCs, then retaliation checks.

    Aggressive turns bump ``hostility_level`` before dialogue. NPCs already engaged by a combat
    contest skip retaliation unless their hostility crossed the threshold (then they must counter).
    """
    mood_snapshot = _snapshot_moods(stage)
    force_uuids: set[UUID] = set()
    if plan_access.is_aggressive(turn.plan):
        force_uuids = _register_aggression(stage, turn, targets)
    combat_engaged = await _converse(stage, turn, targets)
    retaliations = await stage.retaliation.check_retaliation(
        mood_snapshot,
        skip_uuids=combat_engaged - force_uuids,
        force_uuids=force_uuids,
    )
    if retaliations:
        await stage.dialogue.summarize_retaliations(retaliations, turn.player_action)
        turn.raw_outputs.dialogue.extend(turn_outputs.DialogueEntry(**entry) for entry in retaliations)


def _snapshot_moods(stage: Stage) -> dict[UUID, str]:
    return {uuid: npc.current_mood for uuid, npc in stage.game_state.npcs.items()}


async def _converse(stage: Stage, turn: Turn, targets: list[str]) -> set[UUID]:
    """Route the action to the addressed Actors with Decide's anachronism assessment; return combat-engaged UUIDs."""
    dialogue_entries, combat_engaged = await stage.dialogue.handle_dialogue(
        turn.player_action,
        targets,
        is_aggressive=plan_access.is_aggressive(turn.plan),
        contest_info=plan_access.contest_as_dict(turn.plan),
        anachronism_assessment=turn.anachronism,
    )
    turn.raw_outputs.dialogue = [turn_outputs.DialogueEntry.model_validate(entry) for entry in dialogue_entries]
    return combat_engaged


def _register_aggression(stage: Stage, turn: Turn, targets: list[str]) -> set[UUID]:
    """Raise target hostility, broadcast the attack to witnesses, and give threshold-crossers a DEFEND goal."""
    gs = stage.game_state
    force_uuids = hostility.apply_aggressive_turn(gs, targets, turn.player_action)
    if targets:
        director_witness.publish_witnesses(
            gs,
            turn.raw_outputs,
            lambda location_id: [
                director_witness.build_npc_attack_witness(name, turn.player_action, location_id) for name in targets
            ],
        )
        tactical_mod.assign_defend_goals_from_aggression(gs, force_uuids, turn.player_action)
    return force_uuids


def _narrated_action(stage: Stage, action: dice.NPCAction, event: combat.CombatEvent | None) -> str:
    """The Actor describes the attempt. Only the committed roll can establish a wound or death."""
    if event is None or event.kind is not combat.OutcomeKind.PHYSICAL:
        return action.action_description
    labels = narrator_labels.get_narrator_labels(stage.language)
    target = event.target.label_for_player(stage.game_state, event.target.occupation or labels.unknown_someone)
    template = labels.lethal_attack if event.new_value == npc_common.STATUS_DEAD else labels.wounding_attack
    return f"{action.action_description} {template.format(target)}"


async def _resolve_npc_turns(stage: Stage, turn: Turn) -> None:
    """Let every NPC on stage act for itself on turn-counting or aggressive actions.

    Aggressive turns bypass the ``TURN_COUNTING_ACTIONS`` gate: the router sometimes
    labels a punch ``OTHER``, and bystanders must react to visible violence regardless.
    """
    is_aggressive = plan_access.is_aggressive(turn.plan)
    if turn.plan.action_type not in director_context.TURN_COUNTING_ACTIONS and not is_aggressive:
        return
    npc_actions = await stage.npc_turns.resolve_npc_turns(
        turn.player_action,
        witnessed_events=turn.raw_outputs.witnessed_events,
        is_aggressive=is_aggressive,
        player_action_type=turn.plan.action_type,
    )
    resolved = goal_resolution.resolve_actions_aftermath(npc_actions, stage.game_state, stage.memory_manager)
    turn.raw_outputs.npc_turns = [
        turn_outputs.NPCTurnEntry(
            npc_uuid=npc_act.npc_uuid,
            npc_name=npc_act.npc_name,
            action=_narrated_action(stage, npc_act, event),
            action_type=npc_act.action_type,
        )
        for npc_act, event in resolved
    ]
