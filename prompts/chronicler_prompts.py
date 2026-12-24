"""Locale-aware prompt bundle of the World Chronicler; the text lives in ``prompts/<lang>/chronicler.md``."""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import make_bundle_lookup


@dataclass(frozen=True)
class ChroniclerPrompts:
    system: PromptTemplate
    advance: str


get_chronicler_prompts = make_bundle_lookup(
    "chronicler",
    lambda prompts: ChroniclerPrompts(system=prompts.template("system"), advance=prompts.text("advance")),
)
