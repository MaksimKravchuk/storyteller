"""Offline checks for the Russian Narrator cases and their human-labelled evidence."""

import re
from unittest.mock import AsyncMock

import allure
import pytest

from cast.performers.narrator import Narrator
from evals import judge
from evals import test_narrator_response as response
from formatting.entity_lemmatizers import pick_lemmatizer
from tests import _cast_helpers, _factories

pytestmark = [
    allure.epic("Narrative Delivery"),
    allure.feature("Narrator"),
    allure.story("Russian Narrator response eval"),
]


async def _prompt(name: str) -> str:
    narrator = Narrator(llm_client=_factories.make_mock_llm_client(), language="Russian")
    await response.narrate(response.CASES[name], narrator)
    return _cast_helpers.last_user_message(narrator)


@allure.title("The real Russian prompt receives the action, intent and outcome in the right turn phase")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "phase", "label"),
    [
        ("talk", "CONTINUATION", "говорит"),
        ("letter", "CONTINUATION", "говорит"),
        ("square", "NEW_SCENE", "Сцена"),
        ("hail", "NEW_SCENE", "Сцена"),
        ("latch", "CONTINUATION", "Взаимодействие с объектом"),
    ],
)
async def test_response_prompt(name: str, phase: str, label: str) -> None:
    case = response.CASES[name]
    _cast_helpers.assert_markers(
        await _prompt(name),
        present=(f'Действие игрока: "{case.action}"', f"Тип сцены: {phase}", f"{label}: {case.material}", case.intent),
        absent=("Ты прячешь чужое письмо", "Ты достаёшь чужое письмо", "Ты обращаешься к невысокой женщине"),
    )


@allure.title("Only the driver's call differs between the two square prompts")
@pytest.mark.asyncio
async def test_square_pair() -> None:
    quiet = await _prompt("square")
    hail = await _prompt("hail")
    assert response.HAIL not in quiet
    assert hail.replace(" " + response.HAIL, "") == quiet
    assert not response.CASES["square"].reaction
    assert response.CASES["hail"].reaction


@allure.title("Every criterion has both labels and every YES cites the supplied reply")
def test_calibration_evidence() -> None:
    for criterion in response.QUESTIONS:
        labels = {quote is not None for _, key, _, quote in response.CALIBRATION if key == criterion}
        assert labels == {True, False}, criterion
    for name, criterion, prose, quote in response.CALIBRATION:
        assert name in response.CASES and criterion in response.QUESTIONS
        if quote is not None:
            assert judge.quote_matches(quote, prose), (name, criterion, quote)


@allure.title("A judge quoting the player's command instead of the prose returns ERROR")
@pytest.mark.asyncio
async def test_only_prose_is_quotable(monkeypatch: pytest.MonkeyPatch) -> None:
    prose = "Женщина щурится."
    poll = AsyncMock(return_value='{"verdict":"YES","quote":"Достаю из кармана"}')
    monkeypatch.setattr(judge, "resolve_judges", lambda *_args, **_kwargs: [(judge.DEFAULT_JUDGES[0], "test")])
    monkeypatch.setattr(judge, "_call_judge", poll)
    result = await response.ask(response.LETTER, "echo", prose)
    question, _, text = poll.call_args.args[2].partition("\n\nTEXT:\n")
    assert response.LETTER.action in question and response.LETTER.material in question
    assert response.QUESTIONS["echo"] in question
    assert text.split("\n\n")[0] == prose
    assert result.verdict == judge.VERDICT_ERROR


@allure.title("The recorded v252 opening repeats all 17 words of the departure in order after lemmatization")
def test_recorded_departure_word_order() -> None:
    # A reproducible observation about one transcription, never a rule for judging new prose.
    lemma = pick_lemmatizer("Russian")
    words = re.findall(r"\w+", response.SQUARE.action.lower())
    opening = response.V252_SQUARE.split(".", 1)[0]
    reply = map(lemma, re.findall(r"\w+", opening.lower()))
    assert len(words) == 17
    assert all(lemma(word) in reply for word in words)
