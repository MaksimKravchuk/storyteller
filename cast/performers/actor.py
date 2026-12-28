"""Actor — an NPC that speaks and acts in character."""

from __future__ import annotations

from typing import Any

from loguru import logger

from cast.npc.hostility import apply_llm_mood_update, format_hostile_actions_summary
from cast.performers.actor_config import format_past_memories, goal_outcome_var, goal_prompt_vars
from cast.performers.actor_memory import format_accessible_knowledge, select_actor_memories
from cast.performers.base import BasePerformer, LLMJSONError
from cast.scene.observations import observations
from cast.schemas.actor_reply import ActorEnvelope, ActorReply
from knowledge.query import KnowledgeQueryEngine
from llm.base_client import BaseLLMClient
from llm.message import Message, Role
from models.npc_card import NPCCard
from prompts.actor_prompts import get_actor_prompts

_SALVAGE_NARRATION_MAX = 500
# Vars of the prompt sections that render only when set, so they must be dropped between turns.
_OPTIONAL_CONTEXT_KEYS = (
    "past_memories",
    "observations",
    "hostility_level",
    "recent_hostile_actions_summary",
    "goal_kind",
    "goal_target",
    "goal_turns_pursued",
    "goal_description",
    "goal_last_action",
    "goal_progress_notes",
    "goal_coaching",
    "goal_last_outcome",
)


class Actor(BasePerformer):
    """An NPC actor wrapping one ``NPCCard``, with a scope-filtered knowledge view and multi-turn dialogue history."""

    def __init__(
        self,
        *,
        llm_client: BaseLLMClient,
        npc: NPCCard,
        knowledge_query: KnowledgeQueryEngine,
        language: str = "English",
    ):
        prompts = get_actor_prompts(language)
        super().__init__(llm_client=llm_client, system_prompt_template=prompts.system_dialogue)
        self._system_dialogue = prompts.system_dialogue
        self._system_action = prompts.system_action
        self.npc = npc
        self.knowledge_query = knowledge_query
        self.language = language
        self._conversation: list[Message] = []
        self.set_context(language=language)

    async def act(self, input_data: str, context: dict[str, Any]) -> ActorReply:
        """Respond to a player interaction in character.

        ``context`` may carry ``location_name`` and ``is_npc_turn`` (autonomous
        turn: raw action JSON, ``revealed_names=()``). Returns an :class:`ActorReply`.
        """
        self.set_context(
            npc_name=self.npc.name,
            npc_occupation=self.npc.occupation,
            location_name=context.get("location_name", "this place"),
            npc_biography=self.npc.biography,
            personality_traits=", ".join(self.npc.personality_traits),
            speech_style=self.npc.speech_style,
            npc_appearance=self.npc.appearance,
            npc_inventory=", ".join(entry.observed(inspect=True) for entry in self.npc.inventory) or "nothing special",
            accessible_knowledge=format_accessible_knowledge(self.knowledge_query, self.npc),
            current_mood=self.npc.current_mood,
            physical_status=self.npc.physical_status,
        )
        self._set_optional_sections(context)

        if context.get("is_npc_turn"):
            # Mood and status stay as they are: ``NPCTurnResolver`` parses the returned action JSON.
            self.system_prompt_template = self._system_action
            raw = await self._send(input_data, conversation=[])
            self._consume_offscreen_outcome()
            return ActorReply(text=raw.strip())

        self.system_prompt_template = self._system_dialogue
        envelope = await self._produce_envelope(input_data)
        self._consume_offscreen_outcome()

        # Store only the prose narration so multi-turn dialogue context stays clean.
        self._conversation.append(Message(role=Role.USER, body=input_data))
        self._conversation.append(Message(role=Role.ASSISTANT, body=envelope.narration))

        if envelope.mood:
            apply_llm_mood_update(self.npc, envelope.mood)
        if envelope.status:
            self.npc.physical_status = envelope.status

        return ActorReply(text=envelope.narration.strip(), revealed_names=tuple(envelope.revealed_names))

    def _set_optional_sections(self, context: dict[str, Any]) -> None:
        """Set the vars of the optional prompt sections this turn needs.

        Unset vars make PromptTemplate drop the section, so peaceful, goal-less NPCs see no spurious banners.
        """
        self.clear_context(*_OPTIONAL_CONTEXT_KEYS)
        npc = self.npc
        gs = context.get("game_state")
        if gs is not None:
            evidence = observations(gs, npc, context.get("inspection", ""), include_ordinary=True)
            if evidence:
                self.set_context(observations="\n".join(evidence.values()))
                context = {**context, "observed_items": list(evidence)}
        memories = select_actor_memories(npc, self.knowledge_query, context)
        if memories:
            self.set_context(past_memories=format_past_memories(memories))
        if npc.hostility_level > 0 or npc.recent_hostile_actions:
            self.set_context(
                hostility_level=str(npc.hostility_level),
                recent_hostile_actions_summary=format_hostile_actions_summary(npc.recent_hostile_actions),
            )
        self.set_context(**goal_prompt_vars(npc, context.get("goal_target_name"), self.language))
        outcome = goal_outcome_var(npc, self.language)
        if outcome is not None:
            self.set_context(goal_last_outcome=outcome)

    def _consume_offscreen_outcome(self) -> None:
        """Clear the one-shot off-scene outcome once rendered, so the NPC does not repeat a stale reaction."""
        goal = self.npc.life_goal
        if goal is not None:
            goal.last_outcome = None

    async def _produce_envelope(self, input_data: str) -> ActorEnvelope:
        """Call the LLM envelope path; on JSON failure salvage the raw text instead of surfacing a 500."""
        try:
            return await self._send_json(input_data, conversation=self._conversation, response_model=ActorEnvelope)
        except LLMJSONError as exc:
            logger.warning("Actor envelope parse failed for NPC {} ({}): {}", self.npc.name, self.npc.uuid, exc)
            salvaged = (exc.raw_response or "").strip()[:_SALVAGE_NARRATION_MAX]
            return ActorEnvelope(narration=salvaged or "...")
