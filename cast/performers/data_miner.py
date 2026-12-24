"""Data Miner — researches real-world information to create grounded settings."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import UUID

from loguru import logger

from cast import _reliability_metrics as reliability_metrics
from cast.performers import base as _bpc
from cast.schemas.responses import SearchTermsResponse, SettingResponse
from knowledge import graph as knowledge_graph
from knowledge import node as knowledge_node
from models.setting import Setting
from prompts import data_miner_prompts
from research import search

# The full ``Setting`` JSON routinely overflows the 2048 default and truncates mid-stream.
_RESEARCH_MAX_TOKENS = 8000
# Number of search hits folded into a single FACT node by ``ensure_fact``.
_FACT_RESULT_LIMIT = 3


def _result_to_dict(hit: search.SearchResult) -> dict[str, str]:
    """Flatten a search hit into the JSON shape fed to the synthesis prompt."""
    return {"title": hit.title, "url": hit.url, "snippet": hit.snippet}


class DataMiner(_bpc.BasePerformer):
    """Researches real-world data via the search backend and synthesises a structured ``Setting``."""

    def __init__(
        self,
        *,
        llm_client: _bpc.BaseLLMClient,
        search_client: search.BaseSearchClient | None = None,
        language: str = "English",
    ):
        prompts = data_miner_prompts.get_data_miner_prompts(language)
        super().__init__(
            llm_client=llm_client,
            system_prompt_template=prompts.system,
        )
        self._search_terms_template = prompts.search_terms
        self._research_template = prompts.research
        self._search = search_client or search.WikipediaSearchClient()
        self._fact_cache: dict[str, UUID] = {}  # entity name → node UUID
        self._fact_locks: dict[str, asyncio.Lock] = {}  # per-entity asyncio lock
        self.set_context(language=language)

    async def act(self, input_data: str, context: dict[str, Any] | None = None) -> Setting:
        """Research a natural-language setting description (e.g. "Medieval Florence, 1480s") into a ``Setting``."""
        search_terms = await self._extract_search_terms(input_data)
        raw_articles = await self._gather_research(search_terms)
        research_prompt = self._research_template.format(
            setting_request=input_data,
            raw_research=json.dumps(raw_articles, indent=2, ensure_ascii=False),
        )
        setting_data = await self._send_json(
            research_prompt,
            response_model=SettingResponse,
            max_tokens=_RESEARCH_MAX_TOKENS,
        )

        return Setting(
            name=setting_data.name or "Unknown",
            time_period=setting_data.time_period,
            region=setting_data.region,
            summary=setting_data.summary,
            key_persons=[person.model_dump() for person in setting_data.key_persons],
            key_events=[event.model_dump() for event in setting_data.key_events],
            locations=[location.model_dump() for location in setting_data.locations],
            traditions=setting_data.traditions,
            technologies=setting_data.technologies,
            social_structure=setting_data.social_structure,
        )

    async def ensure_fact(
        self,
        name: str,
        kind: str | None = None,
        *,
        graph: knowledge_graph.KnowledgeGraph,
    ) -> knowledge_node.KnowledgeNode | None:
        """Look up or create a world-scoped FACT node for ``name``; ``None`` on any failure.

        Text is the top search snippets joined. A per-entity lock dedupes
        concurrent callers to exactly one fetch.
        """
        cached = self._fact_cache.get(name)
        if cached is not None:
            return graph.get_node(cached)
        lock = self._fact_locks.setdefault(name, asyncio.Lock())
        async with lock:
            cached = self._fact_cache.get(name)
            if cached is not None:
                return graph.get_node(cached)
            try:
                return await self._fetch_and_store_fact(name, kind, graph)
            except Exception:
                logger.exception("ensure_fact: failed to fetch research summary for {!r}", name)
                reliability_metrics.record_fallback("data_miner", "ensure_fact")
                return None

    async def _fetch_and_store_fact(
        self,
        name: str,
        kind: str | None,
        graph: knowledge_graph.KnowledgeGraph,
    ) -> knowledge_node.KnowledgeNode | None:
        hits = await self._search.search(name, max_results=_FACT_RESULT_LIMIT)
        snippets = [hit.snippet for hit in hits[:_FACT_RESULT_LIMIT] if hit.snippet]
        text = "\n\n".join(snippets)
        if not text:
            logger.warning("ensure_fact: empty search result for {!r}", name)
            return None
        node = knowledge_node.KnowledgeNode(
            text=text,
            scope=knowledge_node.KnowledgeScope.WORLD,
            source=knowledge_node.KnowledgeSource.FACT,
            tags=list(filter(None, ["historical_fact", kind])),
        )
        self._fact_cache[name] = graph.add_node(node)
        return node

    async def _gather_research(self, search_terms: list[str]) -> dict[str, list[dict[str, Any]]]:
        """Search every term concurrently and flatten the hits per term."""
        searches = [self._search.search(term) for term in search_terms]
        per_term = await asyncio.gather(*searches)
        raw: dict[str, list[dict[str, Any]]] = {}
        for term, hits in zip(search_terms, per_term, strict=True):
            raw[term] = [_result_to_dict(hit) for hit in hits]
        return raw

    async def _extract_search_terms(self, description: str) -> list[str]:
        """Ask the LLM to generate Wikipedia search terms."""
        prompt = self._search_terms_template.format(setting_request=description)
        search_json = await self._send_json(prompt, response_model=SearchTermsResponse)
        return search_json.search_terms or [description]
