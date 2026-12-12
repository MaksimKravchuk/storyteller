"""Tests for :mod:`cast.scene.player_gesture_phrases` locale tables."""

from __future__ import annotations

import allure

from cast.scene import player_gesture_phrases as gesture_phrases_mod

pytestmark = [allure.epic("Narrative Delivery")]


@allure.feature("Localization")
@allure.story("Gesture phrases")
class TestGesturePhrases:
    @allure.title("Every gesture phrase carries the {0} target slot in both locales")
    def test_phrases_carry_target_slot(self) -> None:
        for language in ("English", "Russian"):
            phrases = gesture_phrases_mod.get_gesture_phrases(language)
            for template in (phrases.examine, phrases.talk, phrases.move):
                assert "{0}" in template
