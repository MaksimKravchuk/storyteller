"""Prompt templates for the Item Generator agent.

The text lives in ``prompts/en/item_generator.md`` and ``prompts/ru/item_generator.md``;
this module loads it and exposes the locale-aware lookup.
"""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import load_prompts
from prompts.locales import Locale, make_locale_lookup

_EN = load_prompts("item_generator", "en")
_RU = load_prompts("item_generator", "ru")

ITEM_GENERATOR_SYSTEM = _EN.template("system")
ITEM_GENERATOR_BATCH = _EN.text("batch")
ITEM_GENERATOR_EXAMINE = _EN.text("examine")
ITEM_GENERATOR_INTERACT = _EN.text("interact")
ITEM_GENERATOR_SYSTEM_RU = _RU.template("system")
ITEM_GENERATOR_BATCH_RU = _RU.text("batch")
ITEM_GENERATOR_EXAMINE_RU = _RU.text("examine")
ITEM_GENERATOR_INTERACT_RU = _RU.text("interact")


@dataclass(frozen=True)
class ItemGeneratorPrompts:
    """Per-locale Item Generator prompt bundle."""

    system: PromptTemplate
    batch: str
    examine: str
    interact: str


get_item_generator_prompts = make_locale_lookup(
    {
        Locale.ENGLISH: ItemGeneratorPrompts(
            system=ITEM_GENERATOR_SYSTEM,
            batch=ITEM_GENERATOR_BATCH,
            examine=ITEM_GENERATOR_EXAMINE,
            interact=ITEM_GENERATOR_INTERACT,
        ),
        Locale.RUSSIAN: ItemGeneratorPrompts(
            system=ITEM_GENERATOR_SYSTEM_RU,
            batch=ITEM_GENERATOR_BATCH_RU,
            examine=ITEM_GENERATOR_EXAMINE_RU,
            interact=ITEM_GENERATOR_INTERACT_RU,
        ),
    }
)
