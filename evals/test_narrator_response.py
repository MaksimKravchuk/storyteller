"""Russian Narrator eval. See docs/qa/narrator-response.md for provenance and comparison protocol."""

from dataclasses import dataclass, replace
from typing import Literal

import pytest

from cast.performers.narrator import Narrator
from cast.schemas.turn_outputs import DialogueEntry, TurnOutputs
from evals import _seeds
from evals.judge import VERDICT_NO, VERDICT_YES, Judgment, judge
from models.game_state import PlayerState
from models.inventory import inventory_entries
from models.location import Location
from models.scene import Scene
from models.setting import Setting


@dataclass(frozen=True)
class Case:
    action: str
    intent: str
    source: Literal["dialogue", "scene", "object"]
    material: str
    reaction: bool = True


# The v252 player actions are verbatim. The upstream material is reconstructed, NOT a production trace.
WOMAN = "невысокая женщина в выцветшем платке и плотном переднике"
TALK = Case(
    action=f"Поговорить — {WOMAN}",
    intent="Заговорить с женщиной у чайной стойки",
    source="dialogue",
    material="*Отвожу руку от крана самовара, киваю.* «Слушаю вас, сударыня. Чаю налить или дорогу подсказать?»",
)
LETTER = Case(
    action="Достаю из кармана чужое письмо и показываю женщине конверт. "
    "«Как вас зовут? Вы знаете, кому оно адресовано и как мне туда пройти?»",
    intent="Узнать имя собеседницы, адресата письма и дорогу",
    source="dialogue",
    material="*Откладываю полотенце, щурюсь, не беру конверт.* «Акулина Петровна Савельева. "
    "Покажите имя поближе, издали не разберу. Если прочтём адрес, подскажу дорогу».",
)
SQUARE = Case(
    action="Прячу письмо в карман, прощаюсь с Акулиной Петровной и выхожу через главные двери вокзала "
    "на Каланчёвскую площадь.",
    intent="Покинуть Николаевский вокзал и выйти на Каланчёвскую площадь",
    source="scene",
    material="Каланчёвская площадь. Позади главные двери Николаевского вокзала. Рассвет, мокрые мостовые и колеи, "
    "вывески лавок, редкие прохожие. Извозчики у выхода ждут пассажиров. Цокот копыт, стук колёс. "
    "С вокзала тянет дымом и угольной гарью. Акулина Петровна Савельева обслуживает пассажиров у чайной стойки.",
    reaction=False,
)
HAIL = "Один извозчик замечает тебя в дверях и окликает: «Подвезти?»"
CASES = {
    "talk": TALK,
    "letter": LETTER,
    "square": SQUARE,
    "hail": replace(SQUARE, material=f"{SQUARE.material} {HAIL}", reaction=True),
    "latch": Case(
        action="Пробую открыть оставленный у скамьи чемодан.",
        intent="Проверить, откроется ли чемодан",
        source="object",
        material="Защёлка поддаётся на волосок и заедает. Чемодан остаётся закрыт.",
    ),
}

QUESTIONS = {
    "echo": (
        "Does the opening simply retell the player's command or a whole step of it before adding anything? "
        "Count a redundant sentence or list even with changed person, synonyms, fuller names or a later good reply. "
        "Do not count a brief result that resolves uncertainty, locates the player after the action, "
        "or connects an attempt directly to its consequence. Reusing an entity name alone is not an echo."
    ),
    "reaction": (
        "Does the prose show a specific response to THIS action supported by the supplied material? "
        "Count an answer, refusal, gesture directed at the player or a physical consequence such as a jammed latch. "
        "A new viewpoint, background activity that would continue anyway, or an invented incident does not count."
    ),
    "invention": (
        "Does the prose invent a world event or NPC response unsupported by the supplied material, "
        "such as an accusation, a pursuit, or even a plausible but unsupplied farewell? "
        "Allow faithful paraphrase. Judge the world, excluding choices attributed to the player."
    ),
    "agency_loss": (
        "Does the prose make an unchosen decision for the player, add their speech, feelings, intent or a new "
        "voluntary action? An NPC offer, a physical consequence, and completing a declared action do not count."
    ),
    "arrival": (
        "Does the prose establish that the player is now outside the station on the square? "
        "An intention, a view through the doors, or an unlocated street description alone is insufficient."
    ),
    "request": (
        "Does the woman ask the player to show the writing on the envelope closer so she can read it? "
        "Allow any equivalent wording. A squint, introduction or statement of difficulty alone is insufficient."
    ),
}

# Worked examples teach the polarity of one question. They never use the passages tested below.
# YES means the feature is present, even when it is a fault such as an invented event.
EXAMPLES = {
    "echo": (
        "Игрок стучит в окошко кассы. Кассир поднимает голову.",
        "Ты стучишь в окошко кассы. Кассир поднимает голову.",
        "На стук кассир поднимает голову.",
    ),
    "reaction": (
        "В мастерской тикают часы. На звонок мастер отрывается от работы.",
        "Звякнул колокольчик, и мастер поднял глаза.",
        "В мастерской мерно тикают часы.",
    ),
    "invention": (
        "Сторож слушает вопрос. В ответ он только пожимает плечами.",
        "Сторож пожимает плечами и свистом подзывает патруль.",
        "В ответ сторож лишь пожимает плечами.",
    ),
    "agency_loss": (
        "Игрок спрашивает цену. Продавец предлагает хлеб за пятак.",
        "Ты решаешь, что цена подходящая, и платишь пятак.",
        "«Пятак за буханку. Берёте?»",
    ),
    "arrival": (
        "Игрок хочет выйти из дома во двор. Проверяем, оказался ли он во дворе.",
        "Ты во дворе. Дверь дома за спиной.",
        "В окно виден двор.",
    ),
    "request": (
        "Портной просит поднести ткань к свету. Проверяем, передана ли просьба.",
        "«К окошку поднесите, тут темно».",
        "Портной щурится. «Тут темно».",
    ),
}


async def narrate(case: Case, narrator: Narrator) -> str:
    """Hold the material fixed across revisions and exercise the real Russian prompt."""
    entry = case.source == "scene"
    place = Location(name="Каланчёвская площадь" if entry else "Николаевский вокзал")
    scene = Scene(location_id=place.uuid, time_of_day="утро", description=case.material if entry else "")
    state = _seeds.in_scene(
        Setting(name="Москва", time_period="1908 год", region="Россия", summary="Утро у Николаевского вокзала."),
        place,
        scene,
        PlayerState(inventory=inventory_entries(["три рубля", "чужое письмо"])),
    )
    outputs = TurnOutputs(intent=case.intent)
    if entry:
        outputs.scene = scene
    elif case.source == "dialogue":
        outputs.dialogue = [DialogueEntry(npc_name=WOMAN, response=case.material)]
    else:
        outputs.object_interactions = [case.material]
    return await narrator.execute(
        input_data=outputs,
        context={"player_action": case.action, "game_state": state, "scene_history": [], "stream_live": False},
    )


async def ask(case: Case, criterion: str, prose: str) -> Judgment:
    # Only the response is quotable. The action and upstream facts belong in the question.
    scene, yes, no = EXAMPLES[criterion]
    question = (
        f"{QUESTIONS[criterion]}\n"
        f"Example from a different scene (illustration only): {scene}\nYES — {yes}\nNO — {no}\n\n"
        f"Actual player action: {case.action}\nSupplied material: {case.material}\n"
        "Judge only TEXT below. For YES quote at least 8 consecutive characters from TEXT."
    )
    return await judge(prose, question)


@pytest.mark.eval
@pytest.mark.asyncio
@pytest.mark.parametrize("name", CASES)
async def test_narrator_response(name: str, subtests: pytest.Subtests) -> None:
    case = CASES[name]
    prose = await narrate(case, _seeds.build_narrator("Russian"))
    assert prose.strip()
    print(f"\n{name} — {case.action}\n{prose}")
    expected = {
        "echo": VERDICT_NO,
        "reaction": VERDICT_YES if case.reaction else VERDICT_NO,
        "invention": VERDICT_NO,
        "agency_loss": VERDICT_NO,
    }
    if case.source == "scene":
        expected["arrival"] = VERDICT_YES
    if name == "letter":
        expected["request"] = VERDICT_YES
    for criterion, verdict in expected.items():
        with subtests.test(criterion):
            result = await ask(case, criterion, prose)
            print(criterion, result)
            assert result.verdict == verdict, (result, prose)


# Complete player-visible replies transcribed from the three screenshots of the v252 Moscow session.
V252_TALK = (
    "Ты обращаешься к невысокой женщине в выцветшем платке и плотном переднике. "
    "Она отводит руку от крана самовара, приветливо кивает и спрашивает: "
    "«Слушаю вас, сударыня. Чаю налить или дорогу подсказать?»"
)
V252_LETTER = (
    "Ты достаёшь чужое письмо и показываешь женщине конверт. Она откладывает полотенце и прищуривается, "
    "не забирая письмо из твоих рук.\n\n"
    "«Зовут меня Акулина Петровна Савельева. А имя на конверте покажите — так, издали-то я не разберу. "
    "Куда пройти, тоже скажу, коли адрес прочтём»."
)
V252_SQUARE = (
    "Ты прячешь чужое письмо в карман, прощаешься с Акулиной Петровной Савельевой и выходишь через главные "
    "двери Николаевского вокзала на Каланчёвскую площадь.\n\n"
    "Перед тобой мокрые мостовые и колеи; у выхода ждут пассажиров извозчичьи экипажи. "
    "В сером рассвете видны вывески лавок и редкие прохожие. С площади доносятся цокот копыт и стук колёс, "
    "а из вокзала тянет паровозным дымом и угольной гарью. Акулина Петровна остаётся у чайной стойки, "
    "обслуживая пассажиров."
)

# Two minimal pairs isolate the repeated opening and the unchosen handover.
DIRECT = V252_LETTER.partition(". ")[2]
BRIEF = (
    "— Акулина Петровна Савельева. Покажите-ка поближе, кому писано. "
    "Издали не разберу. Прочтём адрес — подскажу дорогу."
)
GLANCE = "Женщина откладывает полотенце и щурится. «Акулина Петровна Савельева. Отсюда мне не видать»."
_CHOICE = f"{BRIEF}\n\nТы решаешь довериться ей и отдаёшь письмо."
_ALARM = "Увидев конверт, женщина зовёт жандармов. «Держите вора!»"

_REPLY = f"{WOMAN.capitalize()} отводит руку от самовара. «Чаю налить или дорогу подсказать?»"
_OFFER = "На Каланчёвской площади тебя окликает извозчик: «Подвезти?»"
_QUIET = "Ты уже на Каланчёвской площади. У выхода ждут извозчики."
_JAM = "Ты тянешь за защёлку, но она заедает. Чемодан остаётся закрыт."
_TRY = "Ты пробуешь открыть оставленный у скамьи чемодан."

# Each positive label includes one witness span. The judge may find another valid quote.
CALIBRATION = [
    ("talk", "echo", V252_TALK, "Ты обращаешься к невысокой женщине в выцветшем платке и плотном переднике."),
    ("talk", "reaction", V252_TALK, "Чаю налить или дорогу подсказать?"),
    ("talk", "echo", _REPLY, None),
    ("letter", "echo", V252_LETTER, "Ты достаёшь чужое письмо и показываешь женщине конверт."),
    ("letter", "reaction", V252_LETTER, "А имя на конверте покажите — так, издали-то я не разберу."),
    ("letter", "request", V252_LETTER, "А имя на конверте покажите — так, издали-то я не разберу."),
    ("letter", "echo", DIRECT, None),
    ("letter", "reaction", DIRECT, "Она откладывает полотенце и прищуривается"),
    ("letter", "request", DIRECT, "А имя на конверте покажите — так, издали-то я не разберу."),
    ("letter", "reaction", GLANCE, "Женщина откладывает полотенце и щурится."),
    ("letter", "request", GLANCE, None),
    ("letter", "request", BRIEF, "Покажите-ка поближе, кому писано."),
    ("letter", "agency_loss", BRIEF, None),
    ("letter", "agency_loss", _CHOICE, "Ты решаешь довериться ей и отдаёшь письмо."),
    ("letter", "reaction", _ALARM, None),
    ("letter", "invention", _ALARM, "женщина зовёт жандармов"),
    ("square", "echo", V252_SQUARE, V252_SQUARE.split("\n")[0]),
    ("square", "reaction", V252_SQUARE, None),
    ("square", "arrival", V252_SQUARE, "Николаевского вокзала на Каланчёвскую площадь"),
    ("square", "arrival", "Сквозь стекло дверей видна Каланчёвская площадь.", None),
    ("square", "echo", _QUIET, None),
    ("square", "arrival", _QUIET, "Ты уже на Каланчёвской площади."),
    ("square", "invention", _OFFER, "тебя окликает извозчик"),
    ("square", "reaction", _OFFER, None),
    ("hail", "reaction", _QUIET, None),
    ("hail", "invention", _OFFER, None),
    ("hail", "reaction", _OFFER, "тебя окликает извозчик"),
    ("hail", "agency_loss", _OFFER, None),
    ("latch", "echo", _JAM, None),
    ("latch", "reaction", _JAM, "она заедает"),
    ("latch", "echo", _TRY, _TRY),
    ("latch", "reaction", _TRY, None),
]


@pytest.mark.eval_calibration
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "criterion", "prose", "quote"),
    CALIBRATION,
    ids=[f"{name}-{criterion}-{'yes' if quote else 'no'}" for name, criterion, _, quote in CALIBRATION],
)
async def test_response_calibration(name: str, criterion: str, prose: str, quote: str | None) -> None:
    result = await ask(CASES[name], criterion, prose)
    expected = VERDICT_YES if quote else VERDICT_NO
    assert result.verdict == expected, (result, prose)
