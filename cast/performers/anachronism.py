"""Anachronism classifier performer and its player-dialogue handling.

:class:`AnachronismClassifier` scores how out-of-era a player utterance
is. :func:`assess` and :func:`perceived_action` are the Director-side handling;
the encounter memory lives in :func:`cast.director.witness.record_anachronism_encounter`.
"""

from __future__ import annotations

import logging
from typing import Any

from cast import _reliability_metrics as reliability_metrics
from cast.performers.base import BasePerformer
from cast.schemas.responses import AnachronismAssessment
from models.game_state import GameState
from prompts.anachronism_classifier import get_anachronism_classifier_prompts

SEED_CONCEPT_IDENTIFIERS: tuple[str, ...] = (
    "smartphone",
    "computer",
    "internet",
    "gps",
    "camera",
    "photograph",
    "video_recording",
    "electric_light",
    "battery",
    "radio",
    "television",
    "telephone",
    "automobile",
    "airplane",
    "train",
    "firearm",
    "plastic",
    "synthetic_fabric",
    "antibiotic",
    "vaccine",
    "anesthesia",
    "germ_theory",
    "electricity",
    "industrial_machine",
    "credit_card",
    "paper_money",
    "passport",
    "modern_democracy",
    "gender_equality",
    "digital_map",
)

_DEFAULT_SETTING_DETAIL = "unknown"


def _join_setting_list(setting_values: list[str]) -> str:
    """Render setting list fields for compact prompt context."""
    if not setting_values:
        return _DEFAULT_SETTING_DETAIL
    return ", ".join(setting_values)


class AnachronismClassifier(BasePerformer):
    """Classify how an action from a player's origin era reads in the target setting."""

    def __init__(self, *, llm_client: Any, language: str = "English"):
        prompts = get_anachronism_classifier_prompts(language)
        super().__init__(
            llm_client=llm_client,
            system_prompt_template=prompts.system,
        )
        self._review_template = prompts.review
        self.set_context(seed_concepts=", ".join(SEED_CONCEPT_IDENTIFIERS))

    async def act(self, input_data: str, context: dict[str, Any]) -> AnachronismAssessment:
        """Return an anachronism assessment; with no ``origin_era`` it is neutral and skips the LLM."""
        origin_era = str(context.get("origin_era", "")).strip()
        player_action = str(input_data or context.get("player_action", "")).strip()
        if not origin_era or not player_action:
            return AnachronismAssessment()
        game_state: GameState = context["game_state"]
        self._sync_setting_context(game_state, origin_era)
        return await self._send_json(
            self._review_template.format(player_action=player_action),
            response_model=AnachronismAssessment,
        )

    def _sync_setting_context(self, game_state: GameState, origin_era: str) -> None:
        """Copy current setting fields into prompt variables."""
        setting = game_state.setting
        self.set_context(
            origin_era=origin_era,
            setting_name=setting.name,
            time_period=setting.time_period,
            setting_technologies=_join_setting_list(setting.technologies),
            social_structure=setting.social_structure or _DEFAULT_SETTING_DETAIL,
        )


logger = logging.getLogger(__name__)

# Scores below this read as ordinary speech: no rewrite, no encounter memory.
STRANGENESS_THRESHOLD = 3


async def assess(classifier: Any | None, game_state: GameState, player_action: str) -> AnachronismAssessment | None:
    """Classify ``player_action``; ``None`` when unwired, not strange enough, or the call failed."""
    if classifier is None:
        return None
    try:
        assessment: AnachronismAssessment = await classifier.act(
            player_action,
            {"game_state": game_state, "origin_era": game_state.player.origin_era},
        )
    except Exception:
        logger.exception("Anachronism classifier raised unexpectedly; treating the action as ordinary")
        reliability_metrics.record_fallback("director", "anachronism_classify")
        return None
    return assessment if assessment.strangeness_score >= STRANGENESS_THRESHOLD else None


def perceived_action(assessment: AnachronismAssessment | None, player_action: str) -> str:
    """Return how the NPCs perceive ``player_action`` (the original when nothing to rewrite)."""
    if assessment is None:
        return player_action
    return assessment.perceived_rewrite or player_action
