"""Prompt templates for the Narrator agent.

The text lives in ``prompts/en/narrator.md`` and ``prompts/ru/narrator.md``;
this module loads it and exposes the locale-aware lookup.
"""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import load_prompts
from prompts.locales import Locale, make_locale_lookup

_EN = load_prompts("narrator", "en")
_RU = load_prompts("narrator", "ru")

NARRATOR_SYSTEM = _EN.template("system")
NARRATOR_NARRATE = _EN.template("narrate")
NARRATOR_SYSTEM_RU = _RU.template("system")
NARRATOR_NARRATE_RU = _RU.template("narrate")


@dataclass(frozen=True)
class NarratorPrompts:
    """Per-locale Narrator prompt bundle.

    ``system`` renders as the Narrator's system prompt (role,
    formatting rules, output language instruction). ``narrate`` is the
    per-turn user message template that carries the raw material.
    """

    system: PromptTemplate
    narrate: PromptTemplate


get_narrator_prompts = make_locale_lookup(
    {
        Locale.ENGLISH: NarratorPrompts(system=NARRATOR_SYSTEM, narrate=NARRATOR_NARRATE),
        Locale.RUSSIAN: NarratorPrompts(system=NARRATOR_SYSTEM_RU, narrate=NARRATOR_NARRATE_RU),
    }
)
