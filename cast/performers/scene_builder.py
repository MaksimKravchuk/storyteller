"""Scene Builder — generates scene descriptions from setting + player context."""

from __future__ import annotations

import re
from typing import Any

from loguru import logger

from cast.performers.base import BasePerformer
from cast.scene.place import format_known_places, place_key, resolve_scene_location_id, scene_destination
from cast.schemas.responses import SceneResponse
from knowledge.scene_state import all_scene_deltas
from llm.base_client import BaseLLMClient
from models.game_state import GameState
from models.scene import PointOfInterest, Scene, SceneNPC
from prompts.scene_builder_prompts import get_scene_builder_prompts

_SETTING_SUMMARY_MAX = 1500
_OPENING_ACTION_MARKERS = ("look around", "starting scene")
_SOCIAL_PREMISE_MARKERS = (
    "ask locals",
    "bargain",
    "conspiracy",
    "gossip",
    "informant",
    "investigation",
    "murder",
    "question witnesses",
    "rumor",
    "testimony",
    "witness",
    "показан",
    "расслед",
    "свидетел",
    "слух",
)
_SOCIAL_PATH_MARKERS = (
    "ask",
    "contact",
    "informant",
    "testimony",
    "rumor",
    "witness",
    "показан",
    "спрос",
    "свидетел",
    "слух",
)
_GENERIC_SOCIAL_ROLES = frozenset(
    (
        "beggar",
        "beggars",
        "clerk",
        "clerks",
        "crowd",
        "guard",
        "guards",
        "merchant",
        "merchants",
        "passers-by",
        "passersby",
        "scribe",
        "scribes",
        "vendor",
        "vendors",
    ),
)


def _key_mentioned(object_key: str, scene: Scene) -> bool:
    """Return True when ``object_key`` appears as a whole word (so ``bar`` misses ``barricade``) in the scene."""
    pattern = re.compile(rf"\b{re.escape(object_key.lower())}\b")
    texts = [scene.description, *(name for poi in scene.points_of_interest for name in poi.names)]
    return any(pattern.search(text.lower()) for text in texts)


def _merge_known_object_states(scene: Scene, object_states: dict[str, str]) -> None:
    """Append any tracked object state the LLM omitted from the scene as a synthesized POI.

    Detection is key-presence only (a paraphrased state is not caught); the
    real defence against silent resets is the ``known_object_states`` prompt section.
    """
    for object_key, state_description in object_states.items():
        if not _key_mentioned(object_key, scene):
            scene.points_of_interest.append(PointOfInterest(names=[f"{object_key} ({state_description})"]))


def _current_object_states(game_state: GameState) -> dict[str, str]:
    """Return the ``object_states`` of the player's (else the scene's) current location.

    An id missing from ``game_state.locations`` is logged: it silently disables object-state tracking.
    """
    scene = game_state.current_scene
    location_id = game_state.player.location_id or (scene.location_id if scene else None)
    if not location_id:
        return {}
    location = game_state.locations.get(location_id)
    if location is None:
        logger.warning(
            "SceneBuilder._current_object_states: location_id={0} not in game_state.locations",
            location_id,
        )
        return {}
    return location.object_states


def _scene_from_response(scene_data: SceneResponse, game_state: GameState) -> Scene:
    """Convert a raw LLM ``SceneResponse`` payload into a typed ``Scene``.

    A known place id resolves to its ``Location``; anything else leaves the
    sentinel plus ``place_name`` for the Director to register a new place.
    """
    return Scene(
        location_id=resolve_scene_location_id(scene_data.location_id, game_state.locations),
        place_name=scene_data.location_name,
        description=scene_data.description,
        npcs_present=[SceneNPC(role=role) for role in scene_data.npcs_present],
        points_of_interest=[
            PointOfInterest(names=[raw] if isinstance(raw, str) else raw.names) for raw in scene_data.points_of_interest
        ],
        ambient_description=scene_data.ambient_description,
        time_of_day=scene_data.time_of_day or game_state.game_time,
    )


def _has_social_premise(game_state: GameState) -> bool:
    """Return True when the researched setting text itself is about rumours, witnesses or an investigation."""
    setting = game_state.setting
    chunks = [
        setting.name,
        setting.region,
        setting.summary,
        setting.social_structure,
        *(str(entry) for entry in [*setting.key_persons, *setting.key_events, *setting.locations]),
        *setting.traditions,
    ]
    text = "\n".join(chunks).lower()
    return any(marker in text for marker in _SOCIAL_PREMISE_MARKERS)


class SceneBuilder(BasePerformer):
    """Generates structured scene data for the Narrator to narrate."""

    def __init__(self, *, llm_client: BaseLLMClient, language: str = "English"):
        prompts = get_scene_builder_prompts(language)
        super().__init__(llm_client=llm_client, system_prompt_template=prompts.system)
        self._language = language
        self._generate_template = prompts.generate
        self.set_context(language=language)

    async def act(self, input_data: str, context: dict[str, Any]) -> Scene:
        """Build a ``Scene`` from the player's action; ``context`` must contain ``game_state``."""
        game_state: GameState = context["game_state"]
        travelling = bool(context.get("travelling"))
        self._prime_context(game_state, travelling=travelling)
        prompt = self._generate_template.format(player_action=input_data, time_of_day=game_state.game_time)
        scene_data = await self._send_json(prompt, response_model=SceneResponse)
        scene = _scene_from_response(scene_data, game_state)
        destination = scene_destination(game_state, scene, travelling=travelling)
        if destination is not None:
            _merge_known_object_states(scene, destination.object_states)
        elif not travelling:
            # An unrecognised id during a local rebuild (e.g. sleep) keeps the original place.
            _merge_known_object_states(scene, _current_object_states(game_state))
        self._ensure_social_opening_affordance(scene, input_data, game_state)
        return scene

    def _prime_context(self, game_state: GameState, *, travelling: bool) -> None:
        """Set the system-prompt context for one scene build, adding the optional delta/object-state blocks."""
        scene = game_state.current_scene
        self.clear_context("persistent_world_changes", "known_object_states")
        self.set_context(
            setting_summary=game_state.setting.summary[:_SETTING_SUMMARY_MAX],
            current_location=scene.description if scene else "Starting area",
            time_of_day=game_state.game_time,
            known_places=format_known_places(game_state),
        )
        deltas = all_scene_deltas(game_state.knowledge_graph)
        if deltas:
            # Sort by string form: deterministic and matches the rendered text order.
            lines = [f"- {place_key(uid)}: {' '.join(deltas[uid])}" for uid in sorted(deltas, key=str)]
            self.set_context(persistent_world_changes="\n".join(lines))
        # On a move the destination is still unknown. Only the location-keyed deltas above apply.
        if travelling:
            return
        object_states = _current_object_states(game_state)
        if object_states:
            lines = [f"- {key}: {state}" for key, state in sorted(object_states.items())]
            self.set_context(known_object_states="\n".join(lines))

    def _ensure_social_opening_affordance(self, scene: Scene, input_data: str, game_state: GameState) -> None:
        """Add a deterministic contact when a social-investigation opening lacks one."""
        if not any(marker in input_data.lower() for marker in _OPENING_ACTION_MARKERS):
            return
        if not _has_social_premise(game_state):
            return
        if any(snpc.role.strip().lower() not in _GENERIC_SOCIAL_ROLES for snpc in scene.npcs_present):
            return
        poi_names = (name for poi in scene.points_of_interest for name in poi.names)
        scene_text = "\n".join([scene.description, *poi_names]).lower()
        if any(marker in scene_text for marker in _SOCIAL_PATH_MARKERS):
            return
        if self._language.lower().startswith(("ru", "рус")):
            role = "Аврелия, местная собеседница"
            hint = (
                "Аврелия, местная собеседница, ждет поблизости; у нее можно спросить о слухах, "
                "свидетелях или о том, где найти показания."
            )
        else:
            role = "Aurelia, approachable local contact"
            hint = (
                "Aurelia, an approachable local contact, waits nearby; you can ask about rumors, "
                "witnesses, or where to find testimony."
            )
        scene.npcs_present.append(SceneNPC(role=role))
        scene.description = f"{scene.description} {hint}".strip()
