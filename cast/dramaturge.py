"""Dramaturge — consistency oracle for Narrator output.

Rewrites sentences that contradict the knowledge graph or the scene's
conversation log and passes everything else through. It is **not** a story
editor: no opinion on tone or pacing, and session canon always wins over
historical canon.
"""

from __future__ import annotations

import asyncio
from typing import Any

from cast import _reliability_metrics as reliability_metrics
from cast.base_performer_class import BasePerformer
from cast.schemas.responses import DramaturgeResponse
from knowledge.graph import KnowledgeGraph
from knowledge.node import CanonSource, KnowledgeNode
from loguru import logger
from models.game_state import GameState
from prompts.dramaturge_prompts import get_dramaturge_prompts

_MAX_HISTORICAL_FACTS = 20
_FACT_PREVIEW_CHARS = 240
_MAX_SCENE_HISTORY = 8
_HISTORY_PREVIEW_CHARS = 200
_EMPTY_HISTORY_PLACEHOLDER = "(none)"
_EMPTY_FACTS_PLACEHOLDER = "(none)"


def _format_fact_bullet(node: KnowledgeNode) -> str:
    """Render one historical-canon node as a single bullet line."""
    return "- {0}".format(node.text[:_FACT_PREVIEW_CHARS])


def _format_historical_facts(graph: KnowledgeGraph) -> str:
    """Render up to ``_MAX_HISTORICAL_FACTS`` historical-canon nodes, or a placeholder.

    Session canon is excluded so the player's own accomplishments are never rewritten away.
    """
    historical = [node for node in graph.all_nodes() if node.canon == CanonSource.HISTORICAL]
    if not historical:
        return _EMPTY_FACTS_PLACEHOLDER
    capped = historical[:_MAX_HISTORICAL_FACTS]
    return "\n".join(_format_fact_bullet(node) for node in capped)


def _clean_entity_hints(hints: list[str]) -> list[str]:
    """Strip and filter escalation hints before sending them to DataMiner."""
    return [hint.strip() for hint in hints if hint and hint.strip()]


def _format_scene_history(scene_log: list[dict]) -> str:
    """Render the tail of ``scene_conversation_log`` as compact bullets, or a placeholder."""
    if not scene_log:
        return _EMPTY_HISTORY_PLACEHOLDER
    tail = scene_log[-_MAX_SCENE_HISTORY:]
    lines: list[str] = []
    for entry in tail:
        action = entry.get("player_action", "")
        summary = entry.get("response_summary", "")[:_HISTORY_PREVIEW_CHARS]
        lines.append("- Player: {0} → {1}".format(action, summary))
    return "\n".join(lines)


class Dramaturge(BasePerformer):
    """Consistency oracle that validates Narrator output against canon."""

    def __init__(self, *, llm_client: Any, language: str = "English"):
        prompts = get_dramaturge_prompts(language)
        super().__init__(
            llm_client=llm_client,
            system_prompt_template=prompts.system,
        )
        self._review_template = prompts.review
        self.set_context(language=language)

    async def act(self, input_data: str, context: dict) -> str:
        """Review ``input_data`` and return a consistency-checked narration.

        ``context`` needs ``game_state``; an optional ``data_miner`` gets unknown
        entities escalated. Any review failure returns the original narration —
        the player must never see a half-rewritten passage.
        """
        narration = (input_data or "").strip()
        if not narration:
            return narration
        try:
            verdict = await self._review_narration(narration, context)
        except Exception:
            logger.exception("Dramaturge review failed; falling back to original narration")
            reliability_metrics.record_fallback("dramaturge", "consistency_pass")
            return narration
        return await self._resolve_verdict(verdict, narration, context)

    async def _review_narration(self, narration: str, context: dict) -> DramaturgeResponse:
        """Assemble context and ask the LLM for a consistency verdict (all failures land in ``act``'s fallback)."""
        game_state: GameState = context["game_state"]
        self.set_context(
            setting_name=game_state.setting.name,
            time_period=game_state.setting.time_period,
            historical_facts=_format_historical_facts(game_state.knowledge_graph),
            scene_history=_format_scene_history(game_state.scene_conversation_log),
        )
        return await self._send_json(
            self._review_template.format(narration=narration),
            response_model=DramaturgeResponse,
        )

    async def _resolve_verdict(
        self,
        verdict: DramaturgeResponse,
        narration: str,
        context: dict,
    ) -> str:
        """Decide what to return based on the LLM verdict.

        An empty ``corrected_narration`` is logged as a bug signal and falls back.
        """
        corrected = (verdict.corrected_narration or "").strip()
        if not corrected:
            logger.warning(
                "Dramaturge returned empty corrected_narration "
                "(contradictions={0}, unknown_entities={1}); falling back",
                verdict.contradictions,
                verdict.unknown_entities,
            )
            return narration
        await self._escalate_unknowns(verdict, context)
        if verdict.contradictions:
            logger.info(
                "Dramaturge rewrote {0} contradiction(s): {1}",
                len(verdict.contradictions),
                verdict.contradictions,
            )
        return corrected

    async def _escalate_unknowns(
        self,
        verdict: DramaturgeResponse,
        context: dict,
    ) -> None:
        """Ask DataMiner to fill in the entities in ``verdict.unknown_entities``.

        The narration is already corrected, so escalation failures are logged and never fail the turn.
        """
        data_miner = context.get("data_miner")
        entities = _clean_entity_hints(verdict.unknown_entities)
        if data_miner is None or not entities:
            return
        try:
            await self._run_escalations(data_miner, entities, context["game_state"].knowledge_graph)
        except Exception:
            logger.exception("Dramaturge: entity escalation failed — narration already corrected")
            reliability_metrics.record_fallback("dramaturge", "scene_dispatch")

    async def _run_escalations(
        self,
        data_miner: Any,
        entities: list[str],
        graph: KnowledgeGraph,
    ) -> None:
        """Fan out ``ensure_fact`` lookups concurrently.

        Per-coroutine try/except (not ``return_exceptions=True``) keeps tracebacks
        and lets ``CancelledError`` propagate.
        """
        await asyncio.gather(
            *(self._safe_ensure_fact(data_miner, entity, graph) for entity in entities),
        )

    async def _safe_ensure_fact(
        self,
        data_miner: Any,
        entity: str,
        graph: KnowledgeGraph,
    ) -> None:
        """Call ``ensure_fact`` for one entity, log-and-swallow on failure."""
        try:
            await data_miner.ensure_fact(entity, graph=graph)
        except Exception:
            logger.exception("Dramaturge: ensure_fact escalation failed for {0!r}", entity)
            reliability_metrics.record_fallback("dramaturge", "scene_finalize")
