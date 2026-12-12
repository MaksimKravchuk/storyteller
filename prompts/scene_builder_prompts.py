"""Prompt templates for the Scene Builder agent.

The text lives in ``prompts/en/scene_builder.md`` and ``prompts/ru/scene_builder.md``;
this module loads it and exposes the locale-aware lookup.
"""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import load_prompts
from prompts.locales import Locale, make_locale_lookup

_EN = load_prompts("scene_builder", "en")
_RU = load_prompts("scene_builder", "ru")

SCENE_BUILDER_SYSTEM = _EN.template("system")
SCENE_BUILDER_GENERATE = _EN.text("generate")
SCENE_BUILDER_SYSTEM_RU = _RU.template("system")
SCENE_BUILDER_GENERATE_RU = _RU.text("generate")


@dataclass(frozen=True)
class SceneBuilderPrompts:
    """Per-locale Scene Builder prompt bundle."""

    system: PromptTemplate
    generate: str


get_scene_builder_prompts = make_locale_lookup(
    {
        Locale.ENGLISH: SceneBuilderPrompts(system=SCENE_BUILDER_SYSTEM, generate=SCENE_BUILDER_GENERATE),
        Locale.RUSSIAN: SceneBuilderPrompts(system=SCENE_BUILDER_SYSTEM_RU, generate=SCENE_BUILDER_GENERATE_RU),
    }
)
