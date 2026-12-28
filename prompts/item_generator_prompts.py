"""Locale-aware prompt bundle of the Item Generator; the text lives in ``prompts/<lang>/item_generator.md``."""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import make_bundle_lookup


@dataclass(frozen=True)
class ItemGeneratorPrompts:
    system: PromptTemplate
    starting: str
    batch: str
    examine: str


get_item_generator_prompts = make_bundle_lookup(
    "item_generator",
    lambda prompts: ItemGeneratorPrompts(
        system=prompts.template("system"),
        starting=prompts.text("starting"),
        batch=prompts.text("batch"),
        examine=prompts.text("examine"),
    ),
)
