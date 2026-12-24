"""Memory manager — creates knowledge nodes from interactions and events."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from typing import TYPE_CHECKING
from uuid import UUID

from loguru import logger

from knowledge import charge as charge_presets
from knowledge import memory_dedup
from knowledge import node as _node
from knowledge import salience as salience_presets
from knowledge.graph import KnowledgeGraph
from knowledge.memory_slots import EMPTY_SLOTS, MemoryEvent, MemoryEventResult, MemorySlots, write_event_memory
from models.game_state import INITIAL_GAME_CLOCK, PlayerState

if TYPE_CHECKING:
    from llm.base_client import BaseLLMClient

_SUMMARY_MAX_TOKENS = 200
_SUMMARISER_SYSTEM_PROMPT = (
    "You are a memory summariser for a text adventure game. Output only the summary, nothing else."
)
# Concrete facts are what the player later tests the NPC on ("what was my
# brother's boat called?"); an impression-only summary silently drops them.
_SUMMARISER_USER_PROMPT = (
    "Summarise the following conversation from the NPC's perspective "
    "in 1-3 sentences. Keep every concrete fact the player shared or asked about: "
    "names (including the player's own name), people, places, objects, dates, "
    "requests, offers and promises. Then add the NPC's impression of the player. "
    "Write in the language of the conversation.\n\n"
)

# ``(npc_id, transcript[, slots[, charge]])``; omitted slots are empty and charge defaults to neutral
# (felt charge rides combat / retaliation memories, not chit-chat).
SplitPair = tuple[UUID, str, MemorySlots, charge_presets.ChargePreset]
_BarePair = tuple[UUID, str]
_SlotsPair = tuple[UUID, str, MemorySlots]
DialoguePair = _BarePair | _SlotsPair | SplitPair


def _split_pair(pair: DialoguePair) -> SplitPair:
    """Normalise a 2/3/4-tuple :data:`DialoguePair` to ``(npc_id, log, slots, charge)``."""
    if len(pair) == 4:
        return pair[0], pair[1], pair[2], pair[3]
    if len(pair) == 3:
        return pair[0], pair[1], pair[2], charge_presets.NEUTRAL
    return pair[0], pair[1], EMPTY_SLOTS, charge_presets.NEUTRAL


def _merge_into_duplicate(
    graph: KnowledgeGraph,
    npc_id: UUID,
    summary_text: str,
    charge: charge_presets.ChargePreset,
) -> bool:
    """Fold a near-duplicate summary into the existing node; ``True`` when one exists.

    A stronger charge is raised in place (never lowered) so emotional memory still sees the event.
    """
    duplicate = memory_dedup.find_near_duplicate_memory(graph, npc_id, summary_text)
    if duplicate is None:
        return False
    if charge.base_intensity > duplicate.charge_intensity:
        duplicate.valence = charge.base_valence
        duplicate.charge_intensity = charge.base_intensity
        duplicate.charge_category = charge.category
    return True


def record_player_learned_fact(player: PlayerState, canonical_id: UUID | None) -> None:
    """Add the canonical memory UUID to ``player.learned_facts``; ``None`` is a no-op."""
    if canonical_id is not None:
        player.learned_facts.add(canonical_id)


class MemoryManager:
    """Creates memory nodes from in-game interactions, LLM-summarising conversations."""

    def __init__(
        self,
        graph: KnowledgeGraph,
        llm_client: BaseLLMClient,
    ) -> None:
        self._graph = graph
        self._llm = llm_client

    async def summarize_interactions_batch(
        self,
        pairs: list[DialoguePair],
        game_time: float = INITIAL_GAME_CLOCK,
        location_id: UUID | None = None,
        salience: float = salience_presets.ROUTINE_DIALOGUE,
        subject_id: UUID | None = None,
    ) -> None:
        """Summarise many :data:`DialoguePair` interactions concurrently into memory nodes.

        ``subject_id`` is the entity all summaries this turn are about (typically the player).
        """
        if not pairs:
            return
        splits = [_split_pair(pair) for pair in pairs]
        coros = [self._summarize_one(split, game_time, location_id, salience, subject_id) for split in splits]
        # Best-effort per NPC: the caller wipes the action log afterwards, so an all-or-nothing gather
        # would let one NPC's failure erase every NPC's scene memory. ``CancelledError`` propagates.
        outcomes = await asyncio.gather(*coros, return_exceptions=True)
        for split, outcome in zip(splits, outcomes, strict=True):
            if isinstance(outcome, asyncio.CancelledError):
                raise outcome
            if isinstance(outcome, BaseException):
                logger.opt(exception=outcome).error("Per-NPC interaction summary failed (npc={})", split[0])

    def create_memory_from_event(self, event: MemoryEvent) -> MemoryEventResult:
        """Create memory nodes for all witnesses of an event (see :func:`write_event_memory`)."""
        return write_event_memory(self._graph, event)

    async def _summarize_one(
        self,
        pair: SplitPair,
        game_time: float,
        location_id: UUID | None,
        salience: float,
        subject_id: UUID | None,
    ) -> None:
        """Summarise a single interaction into a memory node linked to an NPC."""
        from llm.message import Message, Role

        npc_id = pair[0]
        charge = pair[3]
        response = await self._llm.send_message(
            messages=[Message(role=Role.USER, body=_SUMMARISER_USER_PROMPT + pair[1])],
            system_prompt=_SUMMARISER_SYSTEM_PROMPT,
            max_tokens=_SUMMARY_MAX_TOKENS,
        )
        summary_text = response.body.strip()
        if not summary_text or _merge_into_duplicate(self._graph, npc_id, summary_text, charge):
            return
        node_id = self._graph.add_node(
            _node.KnowledgeNode(
                text=summary_text,
                scope=_node.KnowledgeScope.LOCAL,
                source=_node.KnowledgeSource.PERSONAL_EXPERIENCE,
                canon=_node.CanonSource.SESSION,
                location_id=location_id,
                timestamp=game_time,
                salience=salience,
                subject_id=subject_id,
                valence=charge.base_valence,
                charge_intensity=charge.base_intensity,
                charge_category=charge.category,
                **asdict(pair[2]),
            ),
        )
        if npc_id in self._graph.digraph:
            self._graph.add_edge(npc_id, node_id, _node.EdgeType.WITNESSED)
        else:
            logger.error(
                "Summary node {} created for unregistered NPC {}; WITNESSED edge dropped, "
                "NPC has no scene memory — NPC registration is out of sync",
                node_id,
                npc_id,
            )
