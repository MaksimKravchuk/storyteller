"""Locale-aware prompt bundle of the anachronism classifier (``prompts/<lang>/anachronism_classifier.md``)."""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import make_bundle_lookup


@dataclass(frozen=True)
class AnachronismClassifierPrompts:
    system: PromptTemplate
    review: str


get_anachronism_classifier_prompts = make_bundle_lookup(
    "anachronism_classifier",
    lambda prompts: AnachronismClassifierPrompts(system=prompts.template("system"), review=prompts.text("review")),
)
