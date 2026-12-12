"""Prompt templates for the World Chronicler agent.

The text lives in ``prompts/en/chronicler.md`` and ``prompts/ru/chronicler.md``;
this module loads it and exposes the locale-aware lookup.
"""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import load_prompts
from prompts.locales import Locale, make_locale_lookup

_EN = load_prompts("chronicler", "en")
_RU = load_prompts("chronicler", "ru")

CHRONICLER_SYSTEM = _EN.template("system")
CHRONICLER_ADVANCE = _EN.text("advance")
CHRONICLER_SYSTEM_RU = _RU.template("system")
CHRONICLER_ADVANCE_RU = _RU.text("advance")


@dataclass(frozen=True)
class ChroniclerPrompts:
    """Per-locale World Chronicler prompt bundle."""

    system: PromptTemplate
    advance: str


get_chronicler_prompts = make_locale_lookup(
    {
        Locale.ENGLISH: ChroniclerPrompts(system=CHRONICLER_SYSTEM, advance=CHRONICLER_ADVANCE),
        Locale.RUSSIAN: ChroniclerPrompts(system=CHRONICLER_SYSTEM_RU, advance=CHRONICLER_ADVANCE_RU),
    }
)
