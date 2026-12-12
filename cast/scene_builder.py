"""Scene Builder — generates scene descriptions from setting + player context."""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from loguru import logger

from cast.scene_place import format_known_places, place_key, resolve_scene_location_id
from cast.base_performer_class import BasePerformer
from cast.schemas.responses import SceneResponse
from knowledge.scene_state import all_scene_deltas
from models.scene import PointOfInterest, Scene, SceneNPC, coerce_point_of_interest
from prompts.scene_builder_prompts import get_scene_builder_prompts

_SETTING_SUMMARY_MAX = 1500
_OPENING_ACTION_MARKERS = (
    "look around",
    "starting scene",
    "describe the starting scene",
)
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


def _format_persistent_world_changes(deltas: dict[UUID, list[str]]) -> str:
    """Render the ``persistent_world_changes`` section; empty input yields ``""`` so the section drops."""
    if not deltas:
        return ""
    lines = []
    # Sort by string form: deterministic and matches the rendered text order.
    for location_id in sorted(deltas, key=str):
        location_deltas = deltas[location_id]
        joined = " ".join(location_deltas)
        lines.append("- {0}: {1}".format(place_key(location_id), joined))
    return "\n".join(lines)


def _format_known_object_states(object_states: dict[str, str]) -> str:
    """Render the ``known_object_states`` section; empty input yields ``""`` so the section drops."""
    if not object_states:
        return ""
    lines: list[str] = []
    for object_key in sorted(object_states):
        lines.append("- {0}: {1}".format(object_key, object_states[object_key]))
    return "\n".join(lines)


def _key_mentioned(object_key: str, scene: Scene) -> bool:
    """Return True when ``object_key`` appears as a whole word (so ``bar`` misses ``barricade``) in the scene."""
    pattern = re.compile(r"\b{0}\b".format(re.escape(object_key.lower())))
    if pattern.search(scene.description.lower()):
        return True
    poi_names = [name.lower() for poi in scene.points_of_interest for name in poi.names]
    return any(pattern.search(name) for name in poi_names)


def _merge_known_object_states(scene: Scene, object_states: dict[str, str]) -> None:
    """Append any tracked object state the LLM omitted from the scene as a synthesized POI.

    Detection is key-presence only (a paraphrased state is not caught); the
    real defence against silent resets is the ``known_object_states`` prompt section.
    """
    for object_key, state_description in object_states.items():
        if not _key_mentioned(object_key, scene):
            scene.points_of_interest.append(
                PointOfInterest(names=["{0} ({1})".format(object_key, state_description)]),
            )


def _current_object_states(game_state: Any) -> dict[str, str]:
    """Return the ``object_states`` dict for the player's (else the scene's) current location.

    An id missing from ``game_state.locations`` is logged: it silently disables object-state tracking.
    """
    player = getattr(game_state, "player", None)
    location_id = player.location_id if player and player.location_id else None
    if not location_id:
        scene = getattr(game_state, "current_scene", None)
        location_id = getattr(scene, "location_id", None) if scene else None
    if not location_id:
        return {}
    location = game_state.locations.get(location_id)
    if location is None:
        logger.warning(
            "SceneBuilder._current_object_states: location_id={0} not in game_state.locations",
            location_id,
        )
        return {}
    return dict(location.object_states)


def _scene_from_response(scene_data: SceneResponse, game_state: Any) -> Scene:
    """Convert a raw LLM ``SceneResponse`` payload into a typed ``Scene``.

    A known place id resolves to its ``Location``; anything else leaves the
    sentinel plus ``place_name`` for the Director to register a new place.
    """
    npcs = [SceneNPC(role=role_str) for role_str in scene_data.npcs_present]
    pois = [
        coerce_point_of_interest(raw if isinstance(raw, str) else raw.model_dump())
        for raw in scene_data.points_of_interest
    ]
    return Scene(
        location_id=resolve_scene_location_id(scene_data.location_id, game_state.locations),
        place_name=scene_data.location_name,
        description=scene_data.description,
        npcs_present=npcs,
        points_of_interest=pois,
        ambient_description=scene_data.ambient_description,
        time_of_day=scene_data.time_of_day or game_state.game_time,
    )


class SceneBuilder(BasePerformer):
    """Generates structured scene data for the Narrator to narrate."""

    def __init__(self, *, llm_client: Any, language: str = "English"):
        prompts = get_scene_builder_prompts(language)
        super().__init__(
            llm_client=llm_client,
            system_prompt_template=prompts.system,
        )
        self._language = language
        self._generate_template = prompts.generate
        self.set_context(language=language)

    async def act(self, input_data: str, context: dict) -> Scene:
        """Build a ``Scene`` from the player's action; ``context`` must contain ``game_state``."""
        from models.game_state import GameState

        game_state: GameState = context["game_state"]
        self._prime_context(game_state)

        prompt = self._generate_template.format(
            player_action=input_data,
            time_of_day=game_state.game_time,
        )
        scene_data = await self._send_json(prompt, response_model=SceneResponse)
        scene = _scene_from_response(scene_data, game_state)
        _merge_known_object_states(scene, _current_object_states(game_state))
        self._ensure_social_opening_affordance(scene, input_data, game_state)
        return scene

    def _ensure_social_opening_affordance(self, scene: Scene, input_data: str, game_state: Any) -> None:
        """Add a deterministic contact when a social-investigation opening lacks one."""
        if not any(marker in input_data.lower() for marker in _OPENING_ACTION_MARKERS):
            return

        setting_text = self._actual_setting_text(game_state)
        if not any(marker in setting_text for marker in _SOCIAL_PREMISE_MARKERS):
            return

        scene_text = "\n".join(
            [scene.description, *[name for poi in scene.points_of_interest for name in poi.names]],
        ).lower()
        has_contact = False
        for snpc in scene.npcs_present:
            if snpc.role.strip().lower() not in _GENERIC_SOCIAL_ROLES:
                has_contact = True
                break
        if has_contact or any(marker in scene_text for marker in _SOCIAL_PATH_MARKERS):
            return

        language = self._language.lower()
        if language.startswith("ru") or language.startswith("russian") or language.startswith("рус"):
            scene.npcs_present.append(SceneNPC(role="Аврелия, местная собеседница"))
            scene.description = (
                (
                    "{0} Аврелия, местная собеседница, ждет поблизости; у нее можно спросить о слухах, "
                    "свидетелях или о том, где найти показания."
                )
                .format(scene.description)
                .strip()
            )
            return
        scene.npcs_present.append(SceneNPC(role="Aurelia, approachable local contact"))
        scene.description = (
            (
                "{0} Aurelia, an approachable local contact, waits nearby; you can ask about rumors, "
                "witnesses, or where to find testimony."
            )
            .format(scene.description)
            .strip()
        )

    def _actual_setting_text(self, game_state: Any) -> str:
        """Return the actual researched setting/premise text used for premise checks."""
        setting = game_state.setting
        chunks = [setting.name, setting.region, setting.summary, setting.social_structure]
        chunks.extend(str(person) for person in setting.key_persons)
        chunks.extend(str(event) for event in setting.key_events)
        chunks.extend(str(location) for location in setting.locations)
        chunks.extend(setting.traditions)
        return "\n".join(chunk for chunk in chunks if chunk).lower()

    def _prime_context(self, game_state: Any) -> None:
        """Set the system-prompt context for one scene build, adding the optional delta/object-state blocks."""
        current_loc = game_state.current_scene.description if game_state.current_scene else "Starting area"
        self.set_context(
            setting_summary=game_state.setting.summary[:_SETTING_SUMMARY_MAX],
            current_location=current_loc,
            time_of_day=game_state.game_time,
            known_places=format_known_places(game_state),
        )
        deltas_block = _format_persistent_world_changes(all_scene_deltas(game_state.knowledge_graph))
        if deltas_block:
            self.set_context(persistent_world_changes=deltas_block)
        object_states_block = _format_known_object_states(_current_object_states(game_state))
        if object_states_block:
            self.set_context(known_object_states=object_states_block)
