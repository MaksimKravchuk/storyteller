"""Locale-aware prompt bundle of the Director; the text lives in ``prompts/<lang>/director.md``."""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import make_bundle_lookup


@dataclass(frozen=True)
class DirectorPrompts:
    system: PromptTemplate
    action_routing: str


get_director_prompts = make_bundle_lookup(
    "director",
    lambda prompts: DirectorPrompts(system=prompts.template("system"), action_routing=prompts.text("action_routing")),
)
