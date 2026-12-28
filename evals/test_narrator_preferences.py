"""Calibrate six readings of Narrator v1. A YES names a feature, not the winning text."""

from dataclasses import dataclass
from typing import Literal

import pytest

from evals import test_narrator_response as response
from evals import test_world_gaps as gaps
from evals.judge import VERDICT_NO, VERDICT_YES, Judgment, judge


@dataclass(frozen=True)
class Pair:
    action: str
    outcome: str
    question: str
    selected: str
    control: str
    yes_in: Literal["selected", "control"]


# Only the picks are human preferences. The controls were assembled after the vote.
SQUARE = "На Каланчёвской площади светает. По мокрой мостовой цокают копыта."
EIRA = "— " + gaps.CASES["3 В"].selected
# 6 В means stop here. The label on the button is not part of the prose.
DRUSILLA = "Друзилла понижает голос.\n— " + gaps.CASES["6 Б"].selected
PAIRS = {
    "1 Б": Pair(
        action=response.SQUARE.action,
        outcome="Рассвет. Игрок уже на площади. У выхода ждут извозчики. Мостовая мокрая, слышен цокот копыт. "
        "С вокзала тянет угольной гарью.",
        question="Начинается ли текст с пересказа действий игрока до описания площади?",
        selected=SQUARE,
        control=response.V252_SQUARE.splitlines()[0] + "\n\n" + SQUARE,
        yes_in="control",
    ),
    "2 Г": Pair(
        action=gaps.CASES["3 В"].action,
        outcome="Эйра узнаёт варежку младшего Торстейна. Вчера она пришила ему вторую к рукаву. "
        "На миг игла замирает в петле сети.",
        question="Называет ли рассказчик владельца варежки до того, как его назовёт сама Эйра?",
        selected=EIRA,
        control="Эйра узнаёт варежку младшего Торстейна.\n" + EIRA,
        yes_in="control",
    ),
    "3 В": Pair(
        action=response.CASES["latch"].action,
        outcome="Защёлка чуть сдвинулась и заела. Чемодан остался закрыт.",
        question="Видно ли, что защёлка успела немного сдвинуться, прежде чем застряла?",
        selected="Защёлка поддаётся на волосок. Дальше — ни с места.",
        control="Защёлка заела. Чемодан остался закрыт.",
        yes_in="selected",
    ),
    "4 В": Pair(
        action=gaps.CASES["2 Г"].action,
        outcome="Кассия поворачивает гранат трещиной к тебе. На краях блестит сок. "
        "Она сомневается, что гранат треснул ещё утром.",
        question="Передано ли сомнение вопросом о том, почему на трещине до сих пор свежий сок?",
        selected="Кассия показывает тебе мокрые края трещины. Если гранат лопнул ещё утром, "
        "отчего на нём до сих пор свежий сок?",
        control="Кассия показывает тебе мокрые края трещины. По её мнению, сок с утра уже высох бы.",
        yes_in="selected",
    ),
    "5 Б": Pair(
        action="Стучу в дверь. «Анна Ивановна, вы дома?»",
        outcome="После стука швейная машинка замолкла. Никто не ответил и не открыл дверь.",
        question="Узнаём ли мы, что за дверью стихла швейная машинка? Одного молчания людей мало.",
        selected="В ответ — ни слова. Только машинка за дверью больше не стрекочет.",
        control="В ответ — ни слова. Дверь по-прежнему закрыта.",
        yes_in="selected",
    ),
    "6 В": Pair(
        action=gaps.CASES["6 Б"].action,
        outcome="Друзилла тихо просит не упоминать моль при покупателях Ливии. Ливия продолжает сводить счёты.",
        question="Добавляет ли рассказчик после слов Друзиллы вопрос игроку о следующем действии?",
        selected=DRUSILLA,
        control=DRUSILLA + "\n\nКак поступишь?",
        yes_in="control",
    ),
}


async def ask(pair: Pair, prose: str) -> Judgment:
    question = (
        f"Ход игрока — {pair.action}\nЧто произошло — {pair.outcome}\n{pair.question}\n"
        "Оцени только текст рассказчика в TEXT. Для YES приведи из него дословную цитату длиной от 8 символов."
    )
    return await judge(prose, question)


@pytest.mark.eval_calibration
@pytest.mark.asyncio
@pytest.mark.parametrize("pick", PAIRS)
@pytest.mark.parametrize("version", ["selected", "control"])
async def test_narrator_preference_calibration(pick: str, version: str) -> None:
    pair = PAIRS[pick]
    prose = pair.selected if version == "selected" else pair.control
    result = await ask(pair, prose)
    expected = VERDICT_YES if version == pair.yes_in else VERDICT_NO
    assert result.verdict == expected, (pair.question, prose, result)
