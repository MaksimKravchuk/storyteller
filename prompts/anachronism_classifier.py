"""Prompt template for the anachronism classifier substrate."""

from __future__ import annotations

from dataclasses import dataclass

from prompts.anachronism_classifier_ru import ANACHRONISM_CLASSIFIER_REVIEW_RU, ANACHRONISM_CLASSIFIER_SYSTEM_RU
from prompts.base_template import PromptTemplate
from prompts.locales import Locale, make_locale_lookup

ANACHRONISM_CLASSIFIER_SYSTEM = PromptTemplate.from_sections(
    (
        "worldview",
        "WORLDVIEW\n"
        "The player character originates from {origin_era}. Judge what would feel unfamiliar, "
        "magical, impossible, taboo, or socially illegible to people in the current setting. "
        "Do not block the player action; classify only the perceived strangeness.",
    ),
    (
        "setting",
        """
        SETTING
        World: {setting_name}
        Time period: {time_period}
        Technologies: {setting_technologies}
        Social structure: {social_structure}
        """,
    ),
    (
        "action",
        "ACTION\n"
        "Compare the player's action against the setting worldview. Then reuse these seed identifiers "
        "when applicable instead of inventing near-synonyms: {seed_concepts}. If no seed applies, "
        "add a concise snake_case identifier. Return score 0 and empty lists/text when the action "
        "contains no meaningful anachronism or unfamiliar concept.",
    ),
)

ANACHRONISM_CLASSIFIER_REVIEW = (
    'Player action: "{player_action}"\n\n'
    "Classify only concepts that people in the setting would perceive as unfamiliar. Output ONLY valid JSON "
    "with this schema:\n"
    "{{\n"
    '  "strangeness_score": 0,\n'
    '  "unfamiliar_concepts": ["canonical_snake_case_identifier"],\n'
    '  "perceived_rewrite": "brief in-world description of the strange action"\n'
    "}}"
)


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
