"""NPC Generator — creates detailed NPC cards, optionally with one life goal per batch."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from loguru import logger

from cast.npc.common import find_npc_by_name
from cast.performers.base import BasePerformer
from cast.scene.place import UNKNOWN_SCENE_LOCATION
from cast.schemas.npc_response import NPCGoalDraft, NPCResponse
from llm.base_client import BaseLLMClient
from models.game_state import GameState
from models.goal import Goal, GoalKind, GoalScope
from models.inventory import inventory_entries
from models.npc_card import NPCCard
from prompts.npc_generator_prompts import get_npc_generator_prompts

_SETTING_SUMMARY_MAX = 1500
_SCENE_DESC_MAX = 200
_SOCIAL_STRUCTURE_MAX = 800
_SHORT_DESCRIPTOR_MAX = 80

# Standing-intent kinds allowed at NPC creation (tactical kinds and the reactive AVOID are not).
# Must match exactly the kinds the npc_generator prompts advertise, or drafts are silently dropped.
_GENERATOR_LIFE_GOAL_KINDS = frozenset(
    (
        GoalKind.KILL,
        GoalKind.PURSUE,
        GoalKind.ACQUIRE,
        GoalKind.PROTECT,
        GoalKind.BEFRIEND,
        GoalKind.COURT,
        GoalKind.GOSSIP,
        GoalKind.TRADE,
        GoalKind.HELP,
        GoalKind.WARN,
        GoalKind.ASK,
    ),
)


def build_life_goal(draft: NPCGoalDraft, game_state: GameState, npc_request: str) -> Goal | None:
    """Convert an ``NPCGoalDraft`` into a :class:`Goal`; ``None`` (logged) for a bad kind or unknown target."""
    if draft.kind not in _GENERATOR_LIFE_GOAL_KINDS:
        logger.warning(
            "NPCGenerator: dropping goal of kind '{0}' for role '{1}' (not allowed at creation)",
            draft.kind.value,
            npc_request,
        )
        return None
    target = find_npc_by_name((draft.target_name or "").strip(), game_state)
    if draft.target_name and target is None:
        logger.warning(
            "NPCGenerator: goal for role '{0}' targets '{1}' which does not match any NPC; dropping",
            npc_request,
            draft.target_name,
        )
        return None
    return Goal(
        scope=GoalScope.LIFE,
        kind=draft.kind,
        description=draft.description,
        target_uuid=target.uuid if target else None,
    )


def _sanitize_short_descriptor(raw: str, npc_request: str) -> str:
    """Strip and truncate the LLM-supplied ``short_descriptor``, warning on oversize values."""
    trimmed = raw.strip()
    if len(trimmed) > _SHORT_DESCRIPTOR_MAX:
        logger.warning(
            "NPCGenerator: short_descriptor for role '{0}' was {1} chars, truncating to {2}",
            npc_request,
            len(trimmed),
            _SHORT_DESCRIPTOR_MAX,
        )
    return trimmed[:_SHORT_DESCRIPTOR_MAX]


def _resolve_npc_location_id(game_state: GameState) -> UUID | None:
    """Fall back to the player's location when the scene carries the unknown-location sentinel."""
    scene = game_state.current_scene
    if scene and scene.location_id != UNKNOWN_SCENE_LOCATION:
        return scene.location_id
    player_loc = game_state.player.location_id
    if scene and player_loc:
        logger.error(
            "NPCGenerator: scene.location_id is UNKNOWN_SCENE_LOCATION; falling back to player location {0}",
            player_loc,
        )
    elif scene:
        logger.error(
            "NPCGenerator: scene.location_id is UNKNOWN_SCENE_LOCATION and player has no location; "
            "NPC will be created with location_id=None",
        )
    return player_loc


def _card_from_response(npc_data: NPCResponse, npc_request: str, game_state: GameState) -> NPCCard:
    """Project an :class:`NPCResponse` into a fresh :class:`NPCCard` located in the current scene."""
    return NPCCard(
        name=npc_data.name or "Unknown",
        biography=npc_data.biography,
        appearance=npc_data.appearance,
        short_descriptor=_sanitize_short_descriptor(npc_data.short_descriptor, npc_request),
        occupation=npc_data.occupation or npc_request,
        personality_traits=npc_data.personality_traits,
        speech_style=npc_data.speech_style or "neutral",
        knowledge_scope=npc_data.knowledge_scope or "local",
        attributes=npc_data.attributes.model_dump(),
        inventory=inventory_entries(npc_data.inventory),
        location_id=_resolve_npc_location_id(game_state),
    )


def _claim_name(card: NPCCard, npc_request: str, taken: set[str]) -> None:
    """Add the card's name to ``taken``, renaming the card first if the LLM ignored ``forbidden_names``.

    Renames log at ``error``: name-matchers silently miss the suffixed form.
    """
    if card.name in taken:
        base = candidate = f"{card.name} ({card.occupation})" if card.occupation else card.name
        suffix = 2
        while candidate in taken:
            candidate = f"{base} [{suffix}]"
            suffix += 1
        logger.error(
            "NPCGenerator: LLM returned taken name '{0}' for role '{1}', renaming to '{2}'",
            card.name,
            npc_request,
            candidate,
        )
        card.name = candidate
    taken.add(card.name)


class NPCGenerator(BasePerformer):
    """Creates NPC cards with bio, appearance, knowledge level, etc."""

    def __init__(self, *, llm_client: BaseLLMClient, language: str = "English"):
        prompts = get_npc_generator_prompts(language)
        super().__init__(llm_client=llm_client, system_prompt_template=prompts.system)
        self._create_template = prompts.create
        self.set_context(language=language)

    async def act(self, input_data: list[str], context: dict[str, Any]) -> list[NPCCard]:
        """Generate one NPC card per role description in ``input_data``.

        Serial, so each call knows the names already taken (parallel calls mode-collapse
        onto one name). At most one NPC per batch gets a life goal.
        """
        game_state: GameState = context["game_state"]
        scene = game_state.current_scene
        self.set_context(
            setting_summary=game_state.setting.summary[:_SETTING_SUMMARY_MAX],
            location_name=scene.description[:_SCENE_DESC_MAX] if scene else "Unknown location",
            social_structure=game_state.setting.social_structure[:_SOCIAL_STRUCTURE_MAX],
        )
        # Every NPC in the story, not just this scene: goal targets and later turns match by name.
        # shortcut: grows with the cast (one name per NPC in the prompt); cap or rank if long games bloat it.
        existing = [npc.name for npc in game_state.npcs.values() if npc.name]
        taken = set(existing)
        cards: list[NPCCard] = []
        goal_given = False
        for npc_request in input_data:
            render_vars = {"npc_request": npc_request}
            if taken:
                render_vars["forbidden_names"] = ", ".join(sorted(taken))
            if existing:
                render_vars["candidate_targets"] = ", ".join(existing)
            npc_data = await self._send_json(self._create_template.render(**render_vars), response_model=NPCResponse)
            card = _card_from_response(npc_data, npc_request, game_state)
            _claim_name(card, npc_request, taken)
            if npc_data.goal is not None and not goal_given:
                card.life_goal = build_life_goal(npc_data.goal, game_state, npc_request)
                goal_given = card.life_goal is not None
            cards.append(card)
        return cards
