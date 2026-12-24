"""Tests for the anachronism classifier substrate."""

from __future__ import annotations

from unittest.mock import AsyncMock

import allure
import pytest
from pydantic import ValidationError

from cast.performers.anachronism import SEED_CONCEPT_IDENTIFIERS, AnachronismClassifier, assess
from cast.schemas.responses import AnachronismAssessment
from knowledge.graph import KnowledgeGraph
from models.game_state import GameState, PlayerState
from models.setting import Setting
from prompts.anachronism_classifier import ANACHRONISM_CLASSIFIER_SYSTEM, get_anachronism_classifier_prompts

pytestmark = [allure.epic("Narrative Delivery"), allure.feature("Anachronism classifier")]

_GAME_STATE = "game_state"
_ORIGIN_ERA = "origin_era"
_PLAYER_ACTION = "player_action"


def _make_game_state(origin_era: str = "") -> GameState:
    return GameState(
        setting=Setting(
            name="Ancient Rome",
            time_period="1st century AD",
            region="Italy",
            summary="The Roman Empire under the early emperors.",
            technologies=["aqueducts", "wax tablets"],
            social_structure="senators, equites, plebs, freedmen, and enslaved people",
        ),
        knowledge_graph=KnowledgeGraph(),
        player=PlayerState(origin_era=origin_era),
    )


def _stub_classifier(assessment: AnachronismAssessment) -> tuple[AnachronismClassifier, AsyncMock]:
    classifier = AnachronismClassifier(llm_client=AsyncMock())
    send_json = AsyncMock(return_value=assessment)
    classifier._send_json = send_json
    return classifier, send_json


@allure.story("Schema validation")
class TestAnachronismAssessmentSchema:
    @allure.title("AnachronismAssessment accepts strangeness scores at both inclusive bounds")
    def test_score_bounds_are_inclusive(self) -> None:
        assert AnachronismAssessment(strangeness_score=0).strangeness_score == 0
        assert AnachronismAssessment(strangeness_score=10).strangeness_score == 10

    @allure.title("AnachronismAssessment rejects strangeness scores outside 0 through 10")
    @pytest.mark.parametrize("score", [-1, 11])
    def test_score_bounds_reject_out_of_range_values(self, score: int) -> None:
        with pytest.raises(ValidationError):
            AnachronismAssessment(strangeness_score=score)


@allure.story("Prompt contract")
class TestAnachronismPrompt:
    @allure.title("System prompt has worldview, setting, and action sections plus seed reuse guidance")
    def test_system_prompt_contains_required_sections(self) -> None:
        rendered = ANACHRONISM_CLASSIFIER_SYSTEM.render(
            origin_era="modern day",
            setting_name="Ancient Rome",
            time_period="1st century AD",
            setting_technologies="aqueducts, wax tablets",
            social_structure="senators and plebs",
            seed_concepts=", ".join(SEED_CONCEPT_IDENTIFIERS),
        )

        assert "WORLDVIEW" in rendered
        assert "SETTING" in rendered
        assert "ACTION" in rendered
        assert "reuse these seed identifiers" in rendered
        assert "smartphone" in rendered

    @allure.title("Canonical seed concepts contain roughly thirty stable snake-case identifiers")
    def test_seed_concepts_are_canonical_identifiers(self) -> None:
        assert 25 <= len(SEED_CONCEPT_IDENTIFIERS) <= 35
        assert "smartphone" in SEED_CONCEPT_IDENTIFIERS
        assert "electric_light" in SEED_CONCEPT_IDENTIFIERS
        assert all(identifier == identifier.lower() for identifier in SEED_CONCEPT_IDENTIFIERS)
        assert all(" " not in identifier for identifier in SEED_CONCEPT_IDENTIFIERS)

    @allure.title("Russian prompt bundle renders localized classifier instructions")
    def test_russian_prompt_bundle_renders_localized_sections(self) -> None:
        prompts = get_anachronism_classifier_prompts("Russian")
        rendered = prompts.system.render(
            origin_era="современность",
            setting_name="Древний Рим",
            time_period="1 век н.э.",
            setting_technologies="акведуки, восковые таблички",
            social_structure="сенаторы и плебеи",
            seed_concepts=", ".join(SEED_CONCEPT_IDENTIFIERS),
        )

        assert "МИРОВОЗЗРЕНИЕ" in rendered
        assert "СЕТТИНГ" in rendered
        assert "ДЕЙСТВИЕ" in rendered
        assert "smartphone" in rendered


@allure.story("Async invocation")
@pytest.mark.asyncio
class TestAnachronismClassifier:
    @allure.title("assess skips the LLM when the player has no origin era or typed nothing")
    @pytest.mark.parametrize(("origin_era", "player_action"), [("", "check the time on my phone"), ("modern day", " ")])
    async def test_nothing_to_classify_skips_llm(self, origin_era: str, player_action: str) -> None:
        classifier, send_json = _stub_classifier(AnachronismAssessment(strangeness_score=9))

        assert await assess(classifier, _make_game_state(origin_era), player_action) is None
        send_json.assert_not_called()

    @allure.title("assess sends the setting and origin era to the LLM and returns a strange-enough verdict")
    async def test_assess_invokes_llm_with_setting_context(self) -> None:
        expected = AnachronismAssessment(
            strangeness_score=9,
            unfamiliar_concepts=["smartphone"],
            perceived_rewrite="a glossy black talisman with no visible flame",
        )
        classifier, send_json = _stub_classifier(expected)

        result = await assess(classifier, _make_game_state("modern day"), "unlock my smartphone and show them the map")

        assert result == expected
        send_json.assert_awaited_once()
        await_args = send_json.await_args
        assert await_args is not None
        assert "unlock my smartphone" in await_args.args[0]
        assert classifier._system_prompt_vars["origin_era"] == "modern day"
        assert "aqueducts" in classifier._system_prompt_vars["setting_technologies"]
        assert "senators" in classifier._system_prompt_vars["social_structure"]
