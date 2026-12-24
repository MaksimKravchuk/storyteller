"""Locale-aware prompt bundle of the Data Miner; the text lives in ``prompts/<lang>/data_miner.md``."""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import make_bundle_lookup


@dataclass(frozen=True)
class DataMinerPrompts:
    system: PromptTemplate
    search_terms: str
    research: str


get_data_miner_prompts = make_bundle_lookup(
    "data_miner",
    lambda prompts: DataMinerPrompts(
        system=prompts.template("system"), search_terms=prompts.text("search_terms"), research=prompts.text("research")
    ),
)
