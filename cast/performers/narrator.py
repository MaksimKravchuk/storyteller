"""Narrator — converts raw scene/action data into literary text."""

from __future__ import annotations

from typing import Any, TypeVar
from uuid import UUID

from loguru import logger

from cast.performers.base import BasePerformer
from cast.performers.narrator_labels import (
    format_aka_label,
    format_scene_npc_label,
    get_narrator_labels,
    resolve_dialogue_npc_label,
)
from cast.scene import visible_entities
from cast.scene.player_context import format_player_appearance, format_player_inventory
from cast.schemas.turn_outputs import DialogueEntry, NPCTurnEntry, TurnOutputs
from llm import turn_stream
from llm.base_client import BaseLLMClient
from llm.reliability_metrics import record_fallback
from models.game_state import GameState
from models.inventory import visible
from models.location import Location
from models.scene import Scene
from prompts.narrator_prompts import get_narrator_prompts

_NARRATION_MAX_TOKENS = 450

# Joins one NPC's several lines of a turn (primary response + retaliation), which otherwise read
# as "and then… and then…". The Narrator prompt documents it as "successive actions".
_MULTI_RESPONSE_SEP = " / "
_EntryT = TypeVar("_EntryT", DialogueEntry, NPCTurnEntry)


def _group_by_npc(entries: list[_EntryT]) -> list[list[_EntryT]]:
    """Group entries by ``npc_uuid`` in first-seen order, so same-named NPCs never collide."""
    groups: dict[UUID | None, list[_EntryT]] = {}
    for entry in entries:
        groups.setdefault(entry.npc_uuid, []).append(entry)
    return list(groups.values())


def dedup_dialogue(entries: list[DialogueEntry]) -> list[DialogueEntry]:
    """Collapse dialogue to one entry per NPC: distinct responses joined, the first contest roll kept."""
    return [
        group[-1].model_copy(
            update={
                "response": _MULTI_RESPONSE_SEP.join(dict.fromkeys(entry.response for entry in group)),
                "contest_roll": next((entry.contest_roll for entry in group if entry.contest_roll), None),
            }
        )
        for group in _group_by_npc(entries)
    ]


def dedup_npc_turns(entries: list[NPCTurnEntry]) -> list[NPCTurnEntry]:
    """Collapse ``npc_turns`` to one entry per NPC: distinct actions joined, the first action type kept."""
    return [
        group[0].model_copy(
            update={"action": _MULTI_RESPONSE_SEP.join(dict.fromkeys(entry.action for entry in group))},
        )
        for group in _group_by_npc(entries)
    ]


def _resolve_current_location(game_state: GameState) -> Location | None:
    """Return the player's current ``Location`` or ``None``.

    An unregistered ``location_id`` is logged: it silently disables prior-damage surfacing.
    """
    scene = game_state.current_scene
    location_id = game_state.player.location_id or (scene.location_id if scene else None)
    if not location_id:
        return None
    location = game_state.locations.get(location_id)
    if location is None:
        logger.warning(
            "Narrator._resolve_current_location: location_id={0} not in game_state.locations",
            location_id,
        )
    return location


def _build_narrator_context_kwargs(game_state: GameState, language: str, is_new_scene: bool) -> dict[str, str]:
    """Build kwargs for ``Narrator.set_context``.

    ``world_mood`` is set on scene entries only: on continuation turns a
    standing mood order turns small actions into atmospheric embroidery.
    """
    ctx_kwargs = {
        "setting_name": game_state.setting.name,
        "time_period": game_state.setting.time_period,
        "time_of_day": game_state.game_time,
        "language": language,
        "player_appearance": format_player_appearance(game_state.player),
        "player_inventory": format_player_inventory(game_state.player),
    }
    mood = game_state.world_state.world_mood
    if mood and is_new_scene:
        ctx_kwargs["world_mood"] = mood
    return ctx_kwargs


class Narrator(BasePerformer):
    """Transforms raw agent outputs into vivid, literary narration (per-locale prompts and labels)."""

    streams_text = True

    def __init__(self, *, llm_client: BaseLLMClient, language: str = "English"):
        prompts = get_narrator_prompts(language)
        super().__init__(llm_client=llm_client, system_prompt_template=prompts.system)
        self._language = language
        self._narrate_template = prompts.narrate
        self._labels = get_narrator_labels(language)

    async def act(self, input_data: TurnOutputs, context: dict[str, Any]) -> str:
        """Transform :class:`TurnOutputs` into a single narrated text string.

        ``context`` must contain ``player_action`` and ``game_state``.
        """
        game_state: GameState = context["game_state"]
        # Best-effort: a bad scene/NPC invariant must not abort the turn.
        try:
            game_state.last_visible_entities = visible_entities.collect_for_turn(input_data, game_state)
        except Exception:
            logger.exception(
                "Narrator.act: collect_for_turn failed; proceeding without visible_entities (turn={0})",
                game_state.turn_count,
            )
            record_fallback("narrator", "visible_entities")
            game_state.last_visible_entities = []

        self.clear_context("world_mood")
        self.set_context(
            **_build_narrator_context_kwargs(game_state, self._language, is_new_scene=input_data.scene is not None)
        )
        prompt = self._narrate_template.render(**self._build_narration_kwargs(input_data, context))
        await turn_stream.emit_stage("narrating")
        with turn_stream.muted(not context.get("stream_live", True)):
            narrated = await self._send(prompt, max_tokens=_NARRATION_MAX_TOKENS)
        return narrated.strip()

    def _build_narration_kwargs(self, input_data: TurnOutputs, context: dict[str, Any]) -> dict[str, str]:
        """Build the narration prompt's variables; an absent one drops its section."""
        labels = self._labels
        is_new_scene = input_data.scene is not None
        kwargs = {
            "player_action": context.get("player_action", ""),
            "raw_material": "\n".join(self._raw_parts(input_data, context["game_state"])) or labels.no_scene_data,
            "scene_type": "NEW_SCENE" if is_new_scene else "CONTINUATION",
        }
        if not is_new_scene and context.get("scene_history"):
            kwargs["scene_history"] = "\n".join(
                labels.scene_history_player_line.format(entry["player_action"], entry.get("response_summary", ""))
                for entry in context["scene_history"]
            )
        if input_data.completed_events:
            kwargs["completed_events"] = "\n".join(f"- {event}" for event in input_data.completed_events)
        wait = input_data.wait_context
        if wait is not None:
            bullets = [
                *(labels.wait_bullet_thread.format(thread.description) for thread in wait.active_threads),
                *(labels.wait_bullet_on_shift.format(npc_label) for npc_label in wait.on_shift_npcs),
                *(labels.wait_bullet_stirring.format(event) for event in wait.imminent_events),
            ]
            if bullets:
                kwargs["wait_context_lines"] = "\n".join(bullets)
                kwargs["hours_waited"] = f"{wait.hours_waited:.1f}"
        if input_data.intent:
            kwargs["turn_intent"] = input_data.intent
        return kwargs

    def _raw_parts(self, input_data: TurnOutputs, game_state: GameState) -> list[str]:
        """Assemble the turn's raw material: scene, dialogue, people, objects, waiting, NPC turns, departures.

        Speaker labels go through the ``known_npcs`` name gate.
        """
        labels = self._labels
        raw_parts = (
            self._scene_parts(input_data.scene, game_state) if input_data.scene else self._prior_damage(game_state)
        )
        if game_state.current_scene:
            ground = game_state.world_state.ground.get(game_state.current_scene.location_id, [])
            objects = ", ".join(entry.summary for entry in visible(ground, carried=False))
            if objects:
                raw_parts.append(labels.notable_things.format(objects))
        for entry in dedup_dialogue(input_data.dialogue):
            speaker = resolve_dialogue_npc_label(
                entry.npc_uuid, entry.npc_name, game_state, unknown_descriptor=labels.unknown_someone
            )
            raw_parts.append(labels.says.format(speaker, entry.response))
        raw_parts.extend(labels.new_person.format(desc) for desc in input_data.new_npcs)
        raw_parts.extend(labels.item_examined.format(desc) for desc in input_data.item_examination)
        raw_parts.extend(labels.object_interaction.format(desc) for desc in input_data.object_interactions)
        if input_data.wait:
            raw_parts.extend(self._wait_parts(input_data))
        for npc_turn in dedup_npc_turns(input_data.npc_turns):
            actor_label = resolve_dialogue_npc_label(
                npc_turn.npc_uuid, npc_turn.npc_name, game_state, unknown_descriptor=labels.unknown_someone
            )
            raw_parts.append(labels.meanwhile.format(actor_label, npc_turn.action))
        raw_parts.extend(labels.someone_departs.format(line) for line in input_data.npc_departures)
        return raw_parts

    def _scene_parts(self, scene: Scene, game_state: GameState) -> list[str]:
        labels = self._labels
        parts = [labels.scene.format(scene.description)]
        if scene.ambient_description:
            parts.append(labels.atmosphere.format(scene.ambient_description))
        if scene.npcs_present:
            people = ", ".join(format_scene_npc_label(snpc, game_state) for snpc in scene.npcs_present)
            parts.append(labels.people_visible.format(people))
        if scene.points_of_interest:
            things = ", ".join(format_aka_label(poi.names) for poi in scene.points_of_interest)
            parts.append(labels.notable_things.format(things))
        return parts

    def _prior_damage(self, game_state: GameState) -> list[str]:
        """Render the place's tracked object states; on scene entries the Scene Builder already merged them."""
        location = _resolve_current_location(game_state)
        if location is None or not location.object_states:
            return []
        damage = "\n".join(f"- {object_key}: {state}" for object_key, state in sorted(location.object_states.items()))
        return [self._labels.prior_damage.format(damage)]

    def _wait_parts(self, input_data: TurnOutputs) -> list[str]:
        """Render the ambient wait material, or a stub line when none was collected."""
        labels = self._labels
        wait = input_data.wait_context
        if wait is None:
            if input_data.wait_reason in (None, "", "voluntary"):
                return [labels.waits_and_observes]
            return [labels.cannot_act.format(input_data.wait_reason)]
        return [
            labels.waits_for_hours.format(wait.hours_waited),
            *(labels.ongoing_thread.format(thread.description) for thread in wait.active_threads),
            *(labels.on_shift_nearby.format(npc_label) for npc_label in wait.on_shift_npcs),
            *(labels.stirring_background.format(event) for event in wait.imminent_events),
        ]
