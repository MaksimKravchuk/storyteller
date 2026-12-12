"""Prompt template for the anachronism classifier substrate.

The text lives in ``prompts/en/anachronism_classifier.md`` and ``prompts/ru/anachronism_classifier.md``;
this module loads it and exposes the locale-aware lookup.
"""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import load_prompts
from prompts.locales import Locale, make_locale_lookup

_EN = load_prompts("anachronism_classifier", "en")
_RU = load_prompts("anachronism_classifier", "ru")

ANACHRONISM_CLASSIFIER_SYSTEM = _EN.template("system")
ANACHRONISM_CLASSIFIER_REVIEW = _EN.text("review")
ANACHRONISM_CLASSIFIER_SYSTEM_RU = _RU.template("system")
ANACHRONISM_CLASSIFIER_REVIEW_RU = _RU.text("review")


@dataclass(frozen=True)
class AnachronismClassifierPrompts:
    """Per-locale anachronism classifier prompt bundle."""

    system: PromptTemplate
    review: str


get_anachronism_classifier_prompts = make_locale_lookup(
    {
        Locale.ENGLISH: AnachronismClassifierPrompts(
            system=ANACHRONISM_CLASSIFIER_SYSTEM,
            review=ANACHRONISM_CLASSIFIER_REVIEW,
        ),
        Locale.RUSSIAN: AnachronismClassifierPrompts(
            system=ANACHRONISM_CLASSIFIER_SYSTEM_RU,
            review=ANACHRONISM_CLASSIFIER_REVIEW_RU,
        ),
    }
)
