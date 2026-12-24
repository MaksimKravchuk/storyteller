"""Locale-aware prompt bundle of the Narrator; the text lives in ``prompts/<lang>/narrator.md``."""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import make_bundle_lookup


@dataclass(frozen=True)
class NarratorPrompts:
    system: PromptTemplate
    narrate: PromptTemplate


get_narrator_prompts = make_bundle_lookup(
    "narrator",
    lambda prompts: NarratorPrompts(system=prompts.template("system"), narrate=prompts.template("narrate")),
)
