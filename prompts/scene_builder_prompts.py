"""Locale-aware prompt bundle of the Scene Builder; the text lives in ``prompts/<lang>/scene_builder.md``."""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import make_bundle_lookup


@dataclass(frozen=True)
class SceneBuilderPrompts:
    system: PromptTemplate
    generate: str


get_scene_builder_prompts = make_bundle_lookup(
    "scene_builder",
    lambda prompts: SceneBuilderPrompts(system=prompts.template("system"), generate=prompts.text("generate")),
)
