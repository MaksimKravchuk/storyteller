"""Anachronism classifier performer and its player-dialogue handling.

:class:`AnachronismClassifier` scores how out-of-era a player utterance
is. :func:`assess` and :func:`perceived_action` are the Director-side handling;
the encounter memory lives in :func:`cast.director.witness.record_anachronism_encounter`.
"""

from __future__ import annotations

import logging
from typing import Any

from cast._reliability_metrics import record_fallback
from cast.performers.base import BasePerformer
from cast.schemas.responses import AnachronismAssessment
from llm.base_client import BaseLLMClient
from models.game_state import GameState
from prompts.anachronism_classifier import get_anachronism_classifier_prompts

logger = logging.getLogger(__name__)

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

# Scores below this read as ordinary speech: no rewrite, no encounter memory.
STRANGENESS_THRESHOLD = 3


class AnachronismClassifier(BasePerformer):
    """Classify how an action from a player's origin era reads in the target setting."""

    def __init__(self, *, llm_client: BaseLLMClient, language: str = "English"):
        prompts = get_anachronism_classifier_prompts(language)
        super().__init__(llm_client=llm_client, system_prompt_template=prompts.system)
        self._review_template = prompts.review
        self.set_context(seed_concepts=", ".join(SEED_CONCEPT_IDENTIFIERS))

    async def act(self, input_data: str, context: dict[str, Any]) -> AnachronismAssessment:
        """Score the player action ``input_data`` against ``context["game_state"]``'s setting."""
        game_state: GameState = context["game_state"]
        setting = game_state.setting
        self.set_context(
            origin_era=game_state.player.origin_era.strip(),
            setting_name=setting.name,
            time_period=setting.time_period,
            setting_technologies=", ".join(setting.technologies) or "unknown",
            social_structure=setting.social_structure or "unknown",
        )
        return await self._send_json(
            self._review_template.format(player_action=input_data.strip()),
            response_model=AnachronismAssessment,
        )


async def assess(
    classifier: AnachronismClassifier | None,
    game_state: GameState,
    player_action: str,
) -> AnachronismAssessment | None:
    """Classify the action of a player from another era.

    ``None`` when there is nothing to classify, it is not strange enough, or the call failed.
    """
    if classifier is None or not game_state.player.origin_era.strip() or not player_action.strip():
        return None
    try:
        assessment = await classifier.act(player_action, {"game_state": game_state})
    except Exception:
        logger.exception("Anachronism classifier raised unexpectedly; treating the action as ordinary")
        record_fallback("director", "anachronism_classify")
        return None
    return assessment if assessment.strangeness_score >= STRANGENESS_THRESHOLD else None


def perceived_action(assessment: AnachronismAssessment | None, player_action: str) -> str:
    """Return how the NPCs perceive ``player_action`` (the original when nothing to rewrite)."""
    if assessment is None:
        return player_action
    return assessment.perceived_rewrite or player_action
