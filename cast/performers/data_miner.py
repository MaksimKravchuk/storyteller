"""Data Miner — researches real-world information to create grounded settings."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from cast.performers.base import BasePerformer
from cast.schemas.responses import SearchTermsResponse, SettingResponse
from llm.base_client import BaseLLMClient
from models.setting import Setting
from prompts.data_miner_prompts import get_data_miner_prompts
from research.search import BaseSearchClient, WikipediaSearchClient

# The full ``Setting`` JSON routinely overflows the 2048 default and truncates mid-stream.
_RESEARCH_MAX_TOKENS = 8000


class DataMiner(BasePerformer):
    """Researches real-world data via the search backend and synthesises a structured ``Setting``."""

    def __init__(
        self,
        *,
        llm_client: BaseLLMClient,
        search_client: BaseSearchClient | None = None,
        language: str = "English",
    ):
        prompts = get_data_miner_prompts(language)
        super().__init__(llm_client=llm_client, system_prompt_template=prompts.system)
        self._search_terms_template = prompts.search_terms
        self._research_template = prompts.research
        self._search = search_client or WikipediaSearchClient()
        self.set_context(language=language)

    async def act(self, input_data: str, context: dict[str, Any] | None = None) -> Setting:
        """Research a natural-language setting description (e.g. "Medieval Florence, 1480s") into a ``Setting``."""
        terms_prompt = self._search_terms_template.format(setting_request=input_data)
        terms = (await self._send_json(terms_prompt, response_model=SearchTermsResponse)).search_terms or [input_data]
        hits_per_term = await asyncio.gather(*(self._search.search(term) for term in terms))
        raw_research = {
            term: [{"title": hit.title, "url": hit.url, "snippet": hit.snippet} for hit in hits]
            for term, hits in zip(terms, hits_per_term, strict=True)
        }
        research_prompt = self._research_template.format(
            setting_request=input_data,
            raw_research=json.dumps(raw_research, indent=2, ensure_ascii=False),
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
            opening_hour=setting_data.opening_hour,
            opening_inventory=setting_data.opening_inventory,
            summary=setting_data.summary,
            key_persons=[person.model_dump() for person in setting_data.key_persons],
            key_events=[event.model_dump() for event in setting_data.key_events],
            locations=[location.model_dump() for location in setting_data.locations],
            traditions=setting_data.traditions,
            technologies=setting_data.technologies,
            social_structure=setting_data.social_structure,
        )
