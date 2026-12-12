"""Prompt templates for the Director agent.

The text lives in ``prompts/en/director.md`` and ``prompts/ru/director.md``;
this module loads it and exposes the locale-aware lookup.
"""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import load_prompts
from prompts.locales import Locale, make_locale_lookup

_EN = load_prompts("director", "en")
_RU = load_prompts("director", "ru")

DIRECTOR_SYSTEM = _EN.template("system")
DIRECTOR_ACTION_ROUTING = _EN.text("action_routing")
DIRECTOR_SYSTEM_RU = _RU.template("system")
DIRECTOR_ACTION_ROUTING_RU = _RU.text("action_routing")


@dataclass(frozen=True)
class DirectorPrompts:
    """Per-locale Director prompt bundle."""

    system: PromptTemplate
    action_routing: str


get_director_prompts = make_locale_lookup(
    {
        Locale.ENGLISH: DirectorPrompts(system=DIRECTOR_SYSTEM, action_routing=DIRECTOR_ACTION_ROUTING),
        Locale.RUSSIAN: DirectorPrompts(system=DIRECTOR_SYSTEM_RU, action_routing=DIRECTOR_ACTION_ROUTING_RU),
    }
)
