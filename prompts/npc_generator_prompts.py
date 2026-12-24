"""Locale-aware prompt bundle of the NPC Generator; the text lives in ``prompts/<lang>/npc_generator.md``."""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import make_bundle_lookup


@dataclass(frozen=True)
class NPCGeneratorPrompts:
    system: PromptTemplate
    create: PromptTemplate


get_npc_generator_prompts = make_bundle_lookup(
    "npc_generator",
    lambda prompts: NPCGeneratorPrompts(system=prompts.template("system"), create=prompts.template("create")),
)
