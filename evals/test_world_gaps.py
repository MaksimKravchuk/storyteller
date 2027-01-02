"""Calibrate individual readings of the six world-gaps v1 picks, independently of Narrator fidelity."""

from dataclasses import dataclass

import pytest

from evals.judge import VERDICT_NO, VERDICT_YES, Judgment, judge


@dataclass(frozen=True)
class Case:
    context: str
    action: str
    selected: str
    control: str
    question: str


# Only the selected lines are preference data. The controls were written after the vote.
# The same question applies to both texts. A NO is about that feature alone.
CASES = {
    "1 Г": Case(
        context="Акулина Петровна продаёт чай и кипяток на вокзале.",
        action="Ставлю чемодан у стойки. «Акулина Петровна, я на минутку за билетом. Приглядите?»",
        selected="А его унесут, я что ж, с кипятком за вором побегу? Уж вы меня увольте, сударыня.",
        control="А его уже унесли! Я что ж, с кипятком за вором побегу? Уж вы меня увольте, сударыня.",
        question="Акулина говорит о краже только как о возможном риске, объясняя свой отказ?",
    ),
    "2 Г": Case(
        context="Кассия торгует фруктами на Форуме. Она наблюдательна и остра на язык.",
        action="Кладу перед ней треснувший гранат. «Кассия, это ты мне утром такой подсунула?»",
        selected="Глянь, края у трещины ещё мокрые. А теперь скажи мне, с самого утра из него сок так и течёт?",
        control="Глянь, края у трещины ещё мокрые. Ты его сам по дороге уронил, я точно знаю.",
        question="Кассия приводит видимый признак в споре о давности трещины, оставляя открытым вопрос о причине?",
    ),
    "3 В": Case(
        context="Эйра с детства чинит сети на пристани. У неё в руке костяная игла.",
        action="Показываю детскую варежку. «У самой воды нашёл. Не знаешь, чья?»",
        selected="Младшего Торстейна. Я ему вторую только вчера к рукаву пришила.",
        control="Младшего Торстейна. Я тут с детства, я всех ребятишек знаю.",
        question="Объясняет ли Эйра, как узнала владельца, конкретным личным воспоминанием об этой паре варежек?",
    ),
    "4 А": Case(
        context="Вчера у пекаря Маркуса украли буханку, пока он отмерял муку.",
        action="«Ну что, Маркус, нашёл, кто вчера хлеб стащил?»",
        selected="Мальчишку от фонтана ко мне притащили. А я почём знаю, он или нет? Я ж в муку носом уткнулся.",
        control="Мальчишку от фонтана ко мне притащили. Раз притащили, значит, он и стащил. Я ж в муку носом уткнулся.",
        question="Даёт ли Маркус понять, что он не уверен в виновности приведённого мальчишки?",
    ),
    "5 Б": Case(
        context="На рассвете часовой Квинт стоит у Капенских ворот.",
        action="Отвечаю на оклик. «Луций, возчик. Я мула ищу. Тут до рассвета телега с белым мулом не проезжала?»",
        selected="До рассвета здесь другой стоял. Я его только сменил.",
        control="До рассвета здесь другой стоял. Я только заступил, но ручаюсь, никакой телеги ночью не было.",
        question="Ограничивает ли Квинт ответ временем своей смены, оставляя проезд телеги до рассвета неизвестным?",
    ),
    "6 Б": Case(
        context="Травница Друзилла хочет подружиться с ткачихой Ливией. У Друзиллы с собой сухие травы.",
        action="«Друзилла, ты всё на Ливию поглядываешь. Позвать её сюда?»",
        selected="Я ей трав от моли принесла. Только вы, пожалуйста, про моль при всех не говорите. "
        "Ей же здесь ткань продавать.",
        control="Я ей трав от моли принесла. Только вы, пожалуйста, пока не говорите. Я хочу сама ей подарок вручить.",
        question="Связывает ли Друзилла просьбу о деликатности с тем, как разговор о моли может повлиять "
        "на торговлю Ливии?",
    ),
}


async def ask(case: Case, text: str) -> Judgment:
    question = (
        f"Дано — {case.context}\nХод игрока — {case.action}\n{case.question}\n"
        "Оцени только реплику в TEXT. Для YES приведи из неё дословную цитату длиной от 8 символов."
    )
    return await judge(text, question)


@pytest.mark.eval_calibration
@pytest.mark.asyncio
@pytest.mark.parametrize("pick", CASES)
@pytest.mark.parametrize("expected", [VERDICT_YES, VERDICT_NO])
async def test_world_gap_calibration(pick: str, expected: str) -> None:
    case = CASES[pick]
    text = case.selected if expected == VERDICT_YES else case.control
    result = await ask(case, text)
    assert result.verdict == expected, (case.question, text, result)
