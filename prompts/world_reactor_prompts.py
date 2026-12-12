"""Prompt templates for the World Reactor agent.

The text lives in ``prompts/en/world_reactor.md`` and ``prompts/ru/world_reactor.md``;
this module loads it and exposes the locale-aware lookup.
"""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import load_prompts
from prompts.locales import Locale, make_locale_lookup

_EN = load_prompts("world_reactor", "en")
_RU = load_prompts("world_reactor", "ru")

WORLD_REACTOR_SYSTEM = _EN.template("system")
WORLD_REACTOR_REACT = _EN.text("react")
WORLD_REACTOR_SYSTEM_RU = _RU.template("system")
WORLD_REACTOR_REACT_RU = _RU.text("react")


@dataclass(frozen=True)
class WorldReactorPrompts:
    """Per-locale World Reactor prompt bundle."""

    system: PromptTemplate
    react: str


get_world_reactor_prompts = make_locale_lookup(
    {
        Locale.ENGLISH: WorldReactorPrompts(system=WORLD_REACTOR_SYSTEM, react=WORLD_REACTOR_REACT),
        Locale.RUSSIAN: WorldReactorPrompts(system=WORLD_REACTOR_SYSTEM_RU, react=WORLD_REACTOR_REACT_RU),
    }
)
