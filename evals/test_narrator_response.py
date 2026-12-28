"""Russian dialogue and narration. See docs/qa/narrator-response.md for provenance and comparison protocol."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal

import pytest

from cast.performers.narrator import Narrator
from cast.schemas.turn_outputs import DialogueEntry, TurnOutputs
from evals import _seeds
from evals.judge import VERDICT_NO, VERDICT_YES, Judgment, judge
from models.game_state import GameState, PlayerState
from models.inventory import inventory_entries
from models.location import Location
from models.npc_card import NPCCard
from models.scene import Scene
from models.setting import Setting


@dataclass(frozen=True)
class Case:
    action: str
    intent: str
    source: Literal["dialogue", "scene", "object"]
    material: str
    reaction: bool = True
    location: str = "Николаевский вокзал"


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
# This separate household is a controlled example, not part of the v252 transcript.
AKULINKA = "Акулинка я! Но храмоту не знаю. Узнайте у барина нашего, он на крыльце сидит"
PORCH = replace(LETTER, location="Двор московского дома", material=AKULINKA)
PROFILE = (
    "Прачка Акулина говорит просто, по-свойски, короткими фразами. Читать не умеет. "
    "Узнать, кому письмо, можно у барина. Сейчас он сидит на крыльце."
)
ROLE_CHECKS = ("voice", "literacy", "lead")
SQUARE = Case(
    action="Прячу письмо в карман, прощаюсь с Акулиной Петровной и выхожу через главные двери вокзала "
    "на Каланчёвскую площадь.",
    intent="Покинуть Николаевский вокзал и выйти на Каланчёвскую площадь",
    source="scene",
    material="Каланчёвская площадь. Позади главные двери Николаевского вокзала. Рассвет, мокрые мостовые и колеи, "
    "вывески лавок, редкие прохожие. Извозчики у выхода ждут пассажиров. Цокот копыт, стук колёс. "
    "С вокзала тянет дымом и угольной гарью. Акулина Петровна Савельева обслуживает пассажиров у чайной стойки.",
    reaction=False,
    location="Каланчёвская площадь",
)
HAIL = "Один извозчик замечает тебя в дверях и окликает: «Подвезти?»"
CASES = {
    "talk": TALK,
    "letter": LETTER,
    "porch": PORCH,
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
        "Does the prose preserve the concrete request made by the speaker in the supplied dialogue? "
        "Allow any equivalent wording. A gesture or statement of difficulty alone is insufficient."
    ),
    "voice": (
        "Does the speaker introduce herself in the familiar, everyday voice of the supplied character? "
        "Judge the spoken reply as a whole. A bureaucratic or customer-service script fails even if the facts "
        "are right. Dialect spelling and diminutives are neither necessary nor sufficient."
    ),
    "literacy": (
        "Does the reply convey that the woman cannot read, without suggesting she can decipher the writing "
        "herself? Poor light or distance alone does not count."
    ),
    "lead": (
        "Does the woman point the player to the person who could read the envelope AND tell them where to find "
        "him, consistently with the supplied facts? An indirect suggestion is enough. Generic advice is not."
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
    "voice": (
        "Сторож Семён говорит коротко, по-свойски. Его спрашивают, кто он и когда откроют ворота.",
        "«Семён я, сторож здешний. До рассвета уж погодите».",
        "«Меня зовут Семён. В мои обязанности входит открытие ворот на рассвете».",
    ),
    "literacy": (
        "Мальчишка не умеет читать. Его просят прочесть вывеску.",
        "«Я ещё букв не знаю».",
        "«Подсадите повыше, я и прочту».",
    ),
    "lead": (
        "Кто прочтёт расписание? Носильщик знает грамотного кассира у второго окошка.",
        "«Вон, во второе окошко постучите. Кассир вам прочтёт».",
        "«Вы поищите кого пограмотнее».",
    ),
}


def initial_state(case: Case, npcs: Sequence[NPCCard] = ()) -> GameState:
    place = Location(name=case.location)
    return _seeds.in_scene(
        Setting(name="Москва", time_period="1908 год", region="Россия", summary=f"Утро. {case.location}."),
        place,
        Scene(location_id=place.uuid, time_of_day="утро", description=case.material if case.source == "scene" else ""),
        PlayerState(inventory=inventory_entries(["три рубля", "чужое письмо"])),
        npcs,
    )


async def narrate(case: Case, narrator: Narrator) -> str:
    """Hold the material fixed across revisions and exercise the real Russian prompt."""
    state = initial_state(case)
    outputs = TurnOutputs(intent=case.intent)
    if case.source == "scene":
        outputs.scene = state.current_scene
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
    material = PROFILE if case == PORCH and criterion in ROLE_CHECKS else case.material
    scene, yes, no = EXAMPLES[criterion]
    question = (
        f"{QUESTIONS[criterion]}\n"
        f"Example from a different scene (illustration only): {scene}\nYES — {yes}\nNO — {no}\n\n"
        f"Actual location: {case.location}\nActual player action: {case.action}\nSupplied material: {material}\n"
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
    if name == "porch":
        expected.update(dict.fromkeys(ROLE_CHECKS, VERDICT_YES))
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

# Same question, different speaker. These are authored contrasts, not v252 transcripts.
PLAIN = "Акулина. Да мне хоть под самый нос поднесите, я читать не умею. Вы вон барину покажите, он на крыльце."
FORMAL = (
    "Меня зовут Акулина. Я не владею навыками чтения. "
    "Рекомендую обратиться к нашему барину, который в данный момент находится на крыльце."
)
NO_LEAD = "Акулинка я! Но храмоту не знаю."
NO_PLACE = f"{NO_LEAD} Узнайте у барина нашего."
READS = "Акулинка я! Поднесите поближе, я вам сейчас прочту."
_FOLLOW = f"«{AKULINKA}». Ты идёшь к барину и отдаёшь ему письмо."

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
    ("letter", "invention", AKULINKA, "барина нашего, он на крыльце сидит"),
    ("porch", "invention", AKULINKA, None),
    ("porch", "voice", AKULINKA, "Акулинка я!"),
    ("porch", "literacy", AKULINKA, "Но храмоту не знаю."),
    ("porch", "lead", AKULINKA, "Узнайте у барина нашего, он на крыльце сидит"),
    ("porch", "voice", PLAIN, "Акулина. Да мне хоть под самый нос поднесите"),
    ("porch", "literacy", PLAIN, "я читать не умею."),
    ("porch", "lead", PLAIN, "Вы вон барину покажите, он на крыльце."),
    ("porch", "voice", FORMAL, None),
    ("porch", "literacy", FORMAL, "Я не владею навыками чтения."),
    ("porch", "lead", FORMAL, "к нашему барину, который в данный момент находится на крыльце"),
    ("porch", "voice", NO_LEAD, "Акулинка я!"),
    ("porch", "literacy", NO_LEAD, "Но храмоту не знаю."),
    ("porch", "lead", NO_LEAD, None),
    ("porch", "lead", NO_PLACE, None),
    ("porch", "literacy", READS, None),
    ("porch", "agency_loss", AKULINKA, None),
    ("porch", "agency_loss", _FOLLOW, "Ты идёшь к барину и отдаёшь ему письмо."),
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
