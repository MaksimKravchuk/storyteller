"""Prompt templates for the Data Miner agent.

The text lives in ``prompts/en/data_miner.md`` and ``prompts/ru/data_miner.md``;
this module loads it and exposes the locale-aware lookup.
"""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import load_prompts
from prompts.locales import Locale, make_locale_lookup

_EN = load_prompts("data_miner", "en")
_RU = load_prompts("data_miner", "ru")

DATA_MINER_SYSTEM = _EN.template("system")
DATA_MINER_SEARCH_TERMS = _EN.text("search_terms")
DATA_MINER_RESEARCH = _EN.text("research")
DATA_MINER_SYSTEM_RU = _RU.template("system")
DATA_MINER_SEARCH_TERMS_RU = _RU.text("search_terms")
DATA_MINER_RESEARCH_RU = _RU.text("research")


@dataclass(frozen=True)
class DataMinerPrompts:
    """Per-locale Data Miner prompt bundle."""

    system: PromptTemplate
    search_terms: str
    research: str


get_data_miner_prompts = make_locale_lookup(
    {
        Locale.ENGLISH: DataMinerPrompts(
            system=DATA_MINER_SYSTEM,
            search_terms=DATA_MINER_SEARCH_TERMS,
            research=DATA_MINER_RESEARCH,
        ),
        Locale.RUSSIAN: DataMinerPrompts(
            system=DATA_MINER_SYSTEM_RU,
            search_terms=DATA_MINER_SEARCH_TERMS_RU,
            research=DATA_MINER_RESEARCH_RU,
        ),
    }
)
