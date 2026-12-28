"""Resolve INTERACT turns on pure scene objects through the World Reactor and commit the effects.

Without it "break the window" left no narration, no persistent state and no
witnesses, and the next visit regenerated a pristine scene. The reactor runs
concurrently per target; every commit (object state, inventory, delayed
events, witness memories) is synchronous, in target order.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy

from loguru import logger

from cast.director.events import schedule_drafts
from cast.director.stage import Stage
from cast.director.witness import emit_witness_memories
from cast.npc.common import initialised_scene_witnesses
from cast.schemas.chronicler_response import ScheduledEventDraft
from cast.schemas.world_effect import ItemChange, WorldEffect
from knowledge.scene_state import record_scene_delta
from llm.turn_event_logger import record_turn_event
from models.game_state import GameState
from models.inventory import Inventory, Money, PhysicalItem, accessible, add_item, remove_item
from prompts.locales import Locale, make_locale_lookup

_item_failure = make_locale_lookup(
    {
        Locale.ENGLISH: "The item action failed.",
        Locale.RUSSIAN: "Действие с предметом не удалось.",
    }
)

# Smallest positive offset so ``EventManager.advance_time`` (which fires ``prev < completes_at <= now``)
# always resolves a zero/negative LLM delay on the very next turn (matches EXAMINE's 0.01h step).
_MIN_DELAY_HOURS = 0.01


async def apply_world_effects(stage: Stage, object_targets: list[str], player_action: str) -> list[WorldEffect]:
    """Run the World Reactor on every object target, commit each effect and return them in target order."""
    reactor = stage.cast.world_reactor
    if reactor is None:
        return []
    gs = stage.game_state
    effects: list[WorldEffect] = await asyncio.gather(
        *(
            reactor.execute(input_data=target, context={"game_state": gs, "player_action": player_action})
            for target in object_targets
        ),
    )
    for target, effect in zip(object_targets, effects, strict=True):
        if not apply_inventory(gs, effect):
            effect.narration = _item_failure(stage.language)
            effect.delta = ""
            continue
        _persist_delta(gs, target, effect.delta)
        _schedule_delayed_events(stage, effect)
        record_turn_event(
            "object_interaction",
            {
                "object_name": target,
                "player_action": player_action,
                "narration": effect.narration,
                "delta": effect.delta,
            },
        )
        emit_witness_memories(stage.memory_manager, gs, initialised_scene_witnesses(gs), effect.delta)
    return effects


def _persist_delta(game_state: GameState, object_key: str, delta_text: str) -> None:
    """Write a non-empty delta to the ``scene_state`` node and ``Location.object_states`` under one guard.

    Both sinks move together so the Narrator's ``Prior damage:`` line matches persisted changes.
    """
    scene = game_state.current_scene
    if not delta_text or not object_key or scene is None:
        return
    record_scene_delta(
        game_state.knowledge_graph,
        location_id=scene.location_id,
        delta_text=delta_text,
        game_time=game_state.game_clock,
    )
    location = game_state.locations.get(scene.location_id)
    if location is None:
        logger.warning(
            "_persist_delta: scene.location_id={0} not in game_state.locations; typed channel skipped",
            scene.location_id,
        )
        return
    location.record_object_state(object_key, delta_text)


def _move(roots: dict[str, Inventory], change: ItemChange) -> bool:
    reachable = {str(entry.uuid): (bag, entry) for root in roots.values() for bag, entry in accessible(root)}
    if change.item_id not in reachable:
        return False
    source, entry = reachable[change.item_id]
    item = entry.item
    if change.opened is not None:
        if not isinstance(item, PhysicalItem) or item.container not in {"open", "closed"}:
            return False
        item.container = "open" if change.opened else "closed"
    if change.destination:
        dest = change.destination
        if dest in roots:
            target = roots[dest]
        elif dest in reachable:
            container = reachable[dest][1]
            if not isinstance(container.item, PhysicalItem) or container.item.container != "open":
                return False
            if container is entry or any(child is container for _, child in accessible(entry.contents)):
                return False
            target = container.contents
        else:
            return False
        source.remove(entry)
        target.append(entry)
        if isinstance(item, PhysicalItem):
            item.placement = "stored"
    if change.placement is not None:
        if isinstance(item, Money):
            return False
        item.placement = change.placement
    return True


def apply_inventory(gs: GameState, effect: WorldEffect) -> bool:
    """Stage a single reaction's changes together. Invalid references never partially move a bag."""
    if not (effect.item_changes or effect.inventory_add or effect.inventory_remove):
        return True

    roots = {"player": gs.player.inventory}
    scene = gs.current_scene
    if scene:
        roots["ground"] = gs.world_state.ground.get(scene.location_id, [])
        for uid in initialised_scene_witnesses(gs):
            roots[str(uid)] = gs.npcs[uid].inventory
    staged = deepcopy(roots)
    if not all(_move(staged, change) for change in effect.item_changes):
        return False
    bag = staged["player"]
    for lost in effect.inventory_remove:
        if not remove_item(bag, lost):
            return False
    for gained in effect.inventory_add:
        add_item(bag, gained, gs.player.uuid)
    for key, root in roots.items():
        if staged[key] != root:
            root[:] = staged[key]
    if scene and roots["ground"]:
        gs.world_state.ground[scene.location_id] = roots["ground"]
    return True


def _schedule_delayed_events(stage: Stage, effect: WorldEffect) -> None:
    """Schedule delayed consequences as LOCAL timeline events at the scene's place."""
    scene = stage.game_state.current_scene
    if scene is None:
        return
    drafts = [
        ScheduledEventDraft(
            name=draft.name,
            hours_from_now=max(draft.hours_from_now, _MIN_DELAY_HOURS),
            location_id=scene.location_id,
            scope="local",
            on_complete_description=draft.on_complete_description,
        )
        for draft in effect.delayed_events
    ]
    schedule_drafts(stage.event_manager, drafts, now=stage.game_state.game_clock)
