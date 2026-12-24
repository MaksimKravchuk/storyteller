"""Locale-aware prompt bundle of the World Reactor; the text lives in ``prompts/<lang>/world_reactor.md``."""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import make_bundle_lookup


@dataclass(frozen=True)
class WorldReactorPrompts:
    system: PromptTemplate
    react: str


get_world_reactor_prompts = make_bundle_lookup(
    "world_reactor",
    lambda prompts: WorldReactorPrompts(system=prompts.template("system"), react=prompts.text("react")),
)
