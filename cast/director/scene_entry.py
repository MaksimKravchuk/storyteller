"""Phase 2 · Mode A · SceneEntry: build the stage, retire the outgoing scene, seat the cast.

Runs on the opening turn, with no current scene, on SLEEP, and on a MOVE that
leaves the scene. No Actor, NPC turn, World Reactor or ticker runs here: the
Narrator describes the new scene straight away.
"""

from __future__ import annotations

from cast.director.stage import Stage, Turn
from cast.npc import goals as npc_goals
from cast.npc.common import known_npc_targets
from cast.scene import place
from cast.scene.log import append_player_action
from cast.schemas import plan_access
from knowledge.rumor import propagate_rumors
from models.game_state import GameState
from models.scene import Scene


async def enter_scene(stage: Stage, turn: Turn) -> None:
    """Log the trigger action, build and pin the new scene, and materialise only brand-new NPCs."""
    gs = stage.game_state
    # Logged before the swap: a MOVE/SLEEP trigger belongs to the scene it ends.
    append_player_action(
        gs,
        turn.plan.action_type,
        turn.observed_action,
        is_aggressive=plan_access.is_aggressive(turn.plan),
    )
    scene: Scene = await stage.cast.scene_builder.execute(
        input_data=turn.player_action, context={"game_state": gs, "travelling": turn.plan.action_type == "MOVE"}
    )
    turn.raw_outputs.scene = scene
    _swap_in_scene(gs, turn, scene)
    await _materialise_new_npcs(stage, turn)
    # Needs stable UUIDs: mirror life-tier KILL/PURSUE into tactical goals for the coming turns.
    npc_goals.promote_life_goals_on_sight(gs)
    npc_goals.tick_tactical_ttl(gs)
    propagate_rumors(gs.knowledge_graph, gs, turn.completed_events)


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
    travelling = turn.plan.action_type == "MOVE"
    place.enter_scene(
        gs, scene, allow_new_place=travelling or outgoing is None, opening=outgoing is None and not travelling
    )


async def _materialise_new_npcs(stage: Stage, turn: Turn) -> None:
    """Generate cards for SceneNPCs without one; seated residents keep their state and memory.

    The Scene Builder's own cast is described by the scene; only NPCs added for
    the plan's targets are announced to the Narrator as new people.
    """
    gs = stage.game_state
    cast = stage.cast
    await stage.dialogue.init_scene_npcs(cast.npc_generator, stage.register_npc, cast.item_generator)
    targets = plan_access.targets(turn.plan)
    if not targets:
        return
    if "npc_generator" not in turn.plan.delegate_to:
        # Only the Director's npc_generator delegate may add strangers; otherwise items would become NPCs.
        targets = known_npc_targets(targets, gs)
    stage.dialogue.ensure_targets_in_scene(targets)
    new_npcs = await stage.dialogue.init_scene_npcs(cast.npc_generator, stage.register_npc, cast.item_generator)
    turn.raw_outputs.new_npcs = [npc.label_for_player(gs, npc.occupation) for npc in new_npcs]
