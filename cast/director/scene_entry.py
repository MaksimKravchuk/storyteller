"""Phase 2 · Mode A · SceneEntry: build the stage, retire the outgoing scene, seat the cast.

Runs on the opening turn, with no current scene, on SLEEP, and on a MOVE that
leaves the scene. No Actor, NPC turn, World Reactor or ticker runs here: the
Narrator describes the new scene straight away.
"""

from __future__ import annotations

from cast.director.stage import Stage, Turn
from cast.npc import common as npc_common
from cast.npc import goals as tactical_mod
from cast.scene import log as scene_log
from cast.scene import place as scene_place
from cast.schemas import plan_access
from models.game_state import GameState
from models.scene import Scene


async def enter_scene(stage: Stage, turn: Turn) -> None:
    """Log the trigger action, build and pin the new scene, and materialise only brand-new NPCs."""
    gs = stage.game_state
    plan = turn.plan
    # Logged before the swap: a MOVE/SLEEP trigger belongs to the scene it ends.
    scene_log.append_player_action(
        gs,
        plan.action_type,
        turn.player_action,
        is_aggressive=plan_access.is_aggressive(plan),
    )
    scene_builder = stage.cast.scene_builder
    scene = await scene_builder.execute(input_data=turn.player_action, context={"game_state": gs})
    turn.raw_outputs.scene = scene
    _swap_in_scene(gs, turn, scene)
    await _materialise_new_npcs(stage, turn)
    # Needs stable UUIDs: mirror life-tier KILL/PURSUE into tactical goals for the coming turns.
    tactical_mod.promote_life_goals_on_sight(gs)
    tactical_mod.tick_tactical_ttl(gs)
    stage.events.propagate_rumors_for_turn(turn.completed_events)


def _swap_in_scene(gs: GameState, turn: Turn, scene: Scene) -> None:
    """Retire the outgoing scene (its log goes to Reflect), then pin *scene* and seat its residents.

    With no outgoing scene the opening action stays in the new log. A MOVE (or
    the first scene) may open a new place; SLEEP keeps the player where they are.
    """
    outgoing = gs.current_scene
    if outgoing is not None:
        turn.outgoing_scene = outgoing
        turn.outgoing_log = list(gs.scene_action_log)
        gs.scene_action_log = []
    gs.current_scene = scene
    gs.scene_number += 1
    gs.scene_conversation_log = []
    is_move = turn.plan.action_type == "MOVE"
    scene_place.enter_scene(gs, scene, allow_new_place=is_move or outgoing is None)


async def _materialise_new_npcs(stage: Stage, turn: Turn) -> None:
    """Generate cards for SceneNPCs without one; seated residents keep their state and memory.

    The Scene Builder's own cast is described by the scene; only NPCs added for
    the plan's targets are announced to the Narrator as new people.
    """
    gs = stage.game_state
    dialogue = stage.dialogue
    await dialogue.init_scene_npcs(stage.cast.npc_generator, stage.register_npc, stage.cast.item_generator)
    targets = plan_access.targets(turn.plan)
    if not targets:
        return
    if "npc_generator" not in plan_access.delegate_to(turn.plan):
        # Only the Director's npc_generator delegate may add strangers; otherwise items would become NPCs.
        targets = npc_common.known_npc_targets(targets, gs)
    dialogue.ensure_targets_in_scene(targets)
    new_npcs = await dialogue.init_scene_npcs(stage.cast.npc_generator, stage.register_npc, stage.cast.item_generator)
    turn.raw_outputs.new_npcs = [npc.label_for_player(gs, npc.occupation) for npc in new_npcs]
