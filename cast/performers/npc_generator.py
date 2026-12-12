"""NPC Generator — creates detailed NPC cards, optionally with one life goal per batch."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from loguru import logger

from cast.npc import common as npc_common
from cast.scene.place import UNKNOWN_SCENE_LOCATION
from cast.performers.base import BasePerformer
from cast.schemas.npc_response import NPCGoalDraft, NPCResponse
from models.goal import Goal, GoalKind, GoalScope
from models.npc_card import NPCCard
from prompts.npc_generator_prompts import get_npc_generator_prompts

# Standing-intent kinds allowed at NPC creation (tactical kinds and the reactive AVOID are not).
# Must match exactly the kinds prompts/npc_generator_prompts.py advertises, or drafts are silently dropped.
_GENERATOR_LIFE_GOAL_KINDS: frozenset[GoalKind] = frozenset(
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


def candidate_goal_targets(game_state: Any) -> list[str]:
    """Return every registered NPC name; a goal target need not be in the current scene."""
    return [npc.name for npc in game_state.npcs.values() if npc.name]


def _resolve_target_uuid(target_name: str | None, game_state: Any) -> UUID | None:
    """Case-insensitive lookup of an NPC by display name (whitespace-trimmed); ``None`` when no match."""
    target = npc_common.find_npc_by_name((target_name or "").strip(), game_state)
    return target.uuid if target else None


def build_life_goal(draft: NPCGoalDraft, game_state: Any, npc_request: str) -> Goal | None:
    """Convert an ``NPCGoalDraft`` into a :class:`Goal`; ``None`` (logged) for a bad kind or unknown target."""
    if draft.kind not in _GENERATOR_LIFE_GOAL_KINDS:
        logger.warning(
            "NPCGenerator: dropping goal of kind '{0}' for role '{1}' (not allowed at creation)",
            draft.kind.value,
            npc_request,
        )
        return None
    target_uuid = _resolve_target_uuid(draft.target_name, game_state)
    if draft.target_name and target_uuid is None:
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
        target_uuid=target_uuid,
    )


_SETTING_SUMMARY_MAX = 1500
_SCENE_DESC_MAX = 200
_SOCIAL_STRUCTURE_MAX = 800
_SHORT_DESCRIPTOR_MAX = 80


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


def _taken_names(game_state: Any) -> set[str]:
    """Collect the names of every NPC in the story, not just this scene (name-based targeting needs uniqueness)."""
    # shortcut: grows with the cast (one name per NPC in the prompt); cap or rank if long games bloat it.
    return {card.name for card in game_state.npcs.values() if card.name}


def _render_vars_for(npc_request: str, game_state: Any, taken_names: set[str]) -> dict[str, str]:
    """Build the create-template render vars, dropping empty optionals."""
    render_vars: dict[str, str] = {"npc_request": npc_request}
    if taken_names:
        render_vars["forbidden_names"] = ", ".join(sorted(taken_names))
    candidate_targets = candidate_goal_targets(game_state)
    if candidate_targets:
        render_vars["candidate_targets"] = ", ".join(candidate_targets)
    return render_vars


def _resolve_npc_location_id(game_state: Any) -> UUID | None:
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
    elif scene and not player_loc:
        logger.error(
            "NPCGenerator: scene.location_id is UNKNOWN_SCENE_LOCATION and player has no location; "
            "NPC will be created with location_id=None",
        )
    return player_loc


def _card_from_response(npc_data: NPCResponse, npc_request: str, game_state: Any) -> NPCCard:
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
        inventory=npc_data.inventory,
        location_id=_resolve_npc_location_id(game_state),
    )


def _disambiguate_name(name: str, occupation: str, taken: set[str]) -> str:
    """Return a deterministic name that does not collide with ``taken`` (LLM ignored ``forbidden_names``)."""
    base = "{0} ({1})".format(name, occupation) if occupation else name
    candidate = base
    suffix = 2
    while candidate in taken:
        candidate = "{0} [{1}]".format(base, suffix)
        suffix += 1
    return candidate


class NPCGenerator(BasePerformer):
    """Creates NPC cards with bio, appearance, knowledge level, etc."""

    def __init__(self, *, llm_client: Any, language: str = "English"):
        prompts = get_npc_generator_prompts(language)
        super().__init__(
            llm_client=llm_client,
            system_prompt_template=prompts.system,
        )
        self._create_template = prompts.create
        self.set_context(language=language)

    async def act(self, input_data: list[str], context: dict) -> list[NPCCard]:
        """Generate one NPC card per role description in ``input_data``.

        Serial, so each call knows the names already taken (parallel calls mode-collapse
        onto one name). At most one NPC per batch gets a life goal.
        """
        from models.game_state import GameState

        game_state: GameState = context["game_state"]

        self.set_context(
            setting_summary=game_state.setting.summary[:_SETTING_SUMMARY_MAX],
            location_name=(
                game_state.current_scene.description[:_SCENE_DESC_MAX]
                if game_state.current_scene
                else "Unknown location"
            ),
            social_structure=game_state.setting.social_structure[:_SOCIAL_STRUCTURE_MAX],
        )

        return await self._generate_batch(
            list(input_data),
            game_state,
            _taken_names(game_state),
        )

    async def _generate_batch(
        self,
        pending: list[str],
        game_state: Any,
        taken_names: set[str],
    ) -> list[NPCCard]:
        """Serially drain ``pending``, spending the per-batch goal budget at most once."""
        goal_budget = 1
        cards: list[NPCCard] = []
        while pending:
            card, goal_budget = await self._generate_with_goal_budget(
                pending.pop(0),
                game_state,
                taken_names,
                goal_budget,
            )
            cards.append(card)
        return cards

    async def _generate_with_goal_budget(
        self,
        npc_request: str,
        game_state: Any,
        taken_names: set[str],
        goal_budget: int,
    ) -> tuple[NPCCard, int]:
        """Generate one card; spend ``goal_budget`` to attach a life-goal at most once per batch."""
        card, goal_draft = await self._generate_unique(npc_request, game_state, taken_names)
        if goal_draft is None or goal_budget <= 0:
            return card, goal_budget
        life_goal = build_life_goal(goal_draft, game_state, npc_request)
        if life_goal is None:
            return card, goal_budget
        card.life_goal = life_goal
        return card, goal_budget - 1

    async def _generate_unique(
        self,
        npc_request: str,
        game_state: Any,
        taken_names: set[str],
    ) -> tuple[NPCCard, NPCGoalDraft | None]:
        """Generate one card (plus its raw goal draft), renaming it if the LLM ignored ``forbidden_names``.

        Renames log at ``error``: name-matchers silently miss the suffixed form.
        """
        card, goal_draft = await self._generate_npc(npc_request, game_state, taken_names)
        if card.name in taken_names:
            disambiguated = _disambiguate_name(card.name, card.occupation, taken_names)
            logger.error(
                "NPCGenerator: LLM returned taken name '{0}' for role '{1}', renaming to '{2}'",
                card.name,
                npc_request,
                disambiguated,
            )
            card.name = disambiguated
        taken_names.add(card.name)
        return card, goal_draft

    async def _generate_npc(
        self,
        npc_request: str,
        game_state: Any,
        taken_names: set[str],
    ) -> tuple[NPCCard, NPCGoalDraft | None]:
        """Generate a single NPC card from a role description."""
        prompt = self._create_template.render(**_render_vars_for(npc_request, game_state, taken_names))
        npc_data = await self._send_json(prompt, response_model=NPCResponse)
        return _card_from_response(npc_data, npc_request, game_state), npc_data.goal
