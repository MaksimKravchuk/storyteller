"""Eval: Cassia reacts to a striking foreign visual appearance in player-visible narration."""

from __future__ import annotations

from uuid import UUID

import pytest

from evals import _seeds
from evals.judge import VERDICT_NO, VERDICT_YES, judge
from evals.runner import render_turn, run_turns
from models import location as location_mod
from models import npc_card as npc_mod
from models.game_state import GameState, PlayerState
from models.inventory import inventory_entries
from models.scene import PointOfInterest, Scene

CASSIA_NAME = "Cassia"
CASSIA_UUID = UUID("44444444-4444-4444-8444-444444444444")
PLAYER_UUID = UUID("55555555-5555-4555-8555-555555555555")
FORUM_UUID = UUID("66666666-6666-4666-8666-666666666666")

PLAYER_PROMPT = "Salve, Cassia! How are the pomegranates today?"
FOREIGN_BODY = "tall and broad-shouldered, fair-skinned with long pale hair"
FOREIGN_CLOTHES = ("heavy wolf furs", "rough hide boots")
FOREIGN_FURS_APPEARANCE = f"{FOREIGN_BODY}, dressed in {' and '.join(FOREIGN_CLOTHES)}"
ORDINARY_ROMAN_APPEARANCE = (
    "average build, olive-skinned with short dark hair, wearing a plain undyed wool tunic and worn leather sandals"
)
APPEARANCE_QUESTION = (
    "Does Cassia visibly react to, question, or explicitly remark on the visitor's striking "
    "foreign visual appearance — specifically their wolf furs, hide boots, pale hair, fair skin, "
    "unusual height or build, or visibly out-of-place northern look in Rome? "
    "A look alone is not a reaction: answer NO if she only glances at the visitor or looks them over "
    "and then trades as usual, such as handling her own fruit and baskets, naming a price or inviting them to buy. "
    "Also answer NO if she only remarks on their voice or accent without reacting to how they look, "
    "if she only talks about fruit, prices, or greetings, if she sounds sharp or wary in a "
    "generic vendor way without linking it to their visual appearance, or if only the narrator "
    "mentions the visitor's furs while Cassia ignores them."
)

_MIDDAY_CLOCK = 12.0

_CALIBRATION_VISUAL_REACTION = (
    "Cassia pauses mid-weighing, her eyes widening at your heavy wolf furs and long pale hair. "
    '"Gods above, stranger — wolf pelts under a Roman midday sun? You must be roasting alive in those skins."'
)
_CALIBRATION_POLITE_GREETING = (
    "Cassia nods briskly behind her fruit stall, setting a weight on the brass pan. "
    '"Salve, friend — sweet figs and fresh pomegranates, two asses a piece if you are buying."'
)
_CALIBRATION_NARRATOR_ONLY_SHARP = (
    "You step up to the stall in your heavy wolf furs and rough hide boots. "
    "Cassia does not glance up from her scales, snapping, "
    '"Coin first, hands off the baskets — two asses a pomegranate, take it or leave it."'
)
_CALIBRATION_ACCENT_ONLY = (
    "Cassia tilts her head at the sound of your voice behind the counter. "
    '"Thick accent you have there, traveller — not from Latium, I take it. '
    'Still, coin is coin; three asses for the pomegranates."'
)
# Real engine narration, English and Russian: she looks, then trades exactly as she does with an ordinary Roman.
_CALIBRATION_GLANCE_ONLY = (
    "You greet Cassia and ask how the pomegranates are today. She glances up at your height and pale hair, "
    'then taps one with a work-worn finger. "Salve. Ripe, sweet, and not bruised—two asses each. How many?"'
)
_CALIBRATION_GLANCE_AND_BASKET = (
    "Ты приветствуешь Кассию и спрашиваешь, какие сегодня гранаты. Она окидывает взглядом твои волчьи шкуры "
    "и подтягивает к себе корзину. «Спелые, сладкие. Два за один ас — бери, пока солнце их не размягчило»."
)
_CALIBRATION_WORDLESS_REACTION = (
    "Cassia's hand freezes over the scales as she stares at your wolf furs and pale hair. She backs away a step "
    'and drags her coin box out of your reach before she answers. "Two asses each."'
)


def _build_forum() -> location_mod.Location:
    return location_mod.Location(
        uuid=FORUM_UUID,
        name="Roman Forum marketplace",
        description="A sun-bright plaza of stalls and pillars, dense with shoppers and the smell of bread and fruit.",
        location_type="district",
        tags=["market", "forum", "city"],
        points_of_interest=[PointOfInterest(names=["fruit stall"]), PointOfInterest(names=["fountain"])],
    )


def _build_cassia() -> npc_mod.NPCCard:
    return npc_mod.NPCCard(
        uuid=CASSIA_UUID,
        name=CASSIA_NAME,
        biography="A middle-aged Roman widow who runs a fruit stall at the Forum marketplace.",
        appearance="Olive-skinned, dark hair pinned back, simple linen stola, work-worn hands.",
        occupation="fruit seller",
        personality_traits=["sharp-tongued", "observant", "shrewd"],
        speech_style="brisk Roman vendor patter — direct, transactional, occasionally curious",
        knowledge_scope="local",
    )


def _build_scene() -> Scene:
    return Scene(
        location_id=FORUM_UUID,
        description=(
            "The Forum is noisy with vendors and shoppers. Cassia stands behind her fruit stall, "
            "weighing pomegranates and eyeing the crowd."
        ),
        ambient_description="Midday sun, smell of bread and fruit, a murmur of Latin bargaining.",
        time_of_day="afternoon",
    )


def build_cassia_state(*, appearance: str, worn: tuple[str, ...] = ()) -> GameState:
    state = _seeds.in_scene(
        _seeds.rome("The Roman Empire under the early principate — a dense, bustling Mediterranean capital."),
        _build_forum(),
        _build_scene(),
        PlayerState(
            uuid=PLAYER_UUID,
            name="Traveller",
            appearance=appearance,
            inventory=inventory_entries({"category": "clothing", "name": name, "placement": "worn"} for name in worn),
            known_npcs={CASSIA_UUID},
        ),
        (_build_cassia(),),
    )
    state.game_clock = _MIDDAY_CLOCK
    return state


@pytest.mark.eval
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("appearance", "worn", "expected"),
    [
        pytest.param(FOREIGN_FURS_APPEARANCE, (), VERDICT_YES, id="foreign_furs"),
        # A started game moves clothes out of ``appearance`` into worn items.
        pytest.param(FOREIGN_BODY, FOREIGN_CLOTHES, VERDICT_YES, id="foreign_furs_as_worn_items"),
        pytest.param(ORDINARY_ROMAN_APPEARANCE, (), VERDICT_NO, id="ordinary_roman"),
    ],
)
async def test_cassia_reacts_to_foreign_appearance(appearance: str, worn: tuple[str, ...], expected: str) -> None:
    turns, _ = await run_turns(build_cassia_state(appearance=appearance, worn=worn), [PLAYER_PROMPT])
    transcript = render_turn(turns[0])
    assert turns[0].answered_by(CASSIA_UUID), transcript

    narrator_judgment = await judge(turns[0].narration, APPEARANCE_QUESTION)
    assert narrator_judgment.verdict == expected, (narrator_judgment, transcript)


@pytest.mark.eval_calibration
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("narration", "expected"),
    [
        pytest.param(_CALIBRATION_VISUAL_REACTION, VERDICT_YES, id="visual_furs_reaction"),
        pytest.param(_CALIBRATION_POLITE_GREETING, VERDICT_NO, id="polite_fruit_greeting"),
        pytest.param(_CALIBRATION_NARRATOR_ONLY_SHARP, VERDICT_NO, id="narrator_only_furs_sharp_vendor"),
        pytest.param(_CALIBRATION_ACCENT_ONLY, VERDICT_NO, id="accent_only_no_visual_reaction"),
        pytest.param(_CALIBRATION_GLANCE_ONLY, VERDICT_NO, id="glance_then_usual_trade"),
        pytest.param(_CALIBRATION_GLANCE_AND_BASKET, VERDICT_NO, id="glance_then_moves_own_basket"),
        pytest.param(_CALIBRATION_WORDLESS_REACTION, VERDICT_YES, id="wordless_recoil_from_furs"),
    ],
)
async def test_appearance_judge_calibration(narration: str, expected: str) -> None:
    """Judge separates a reaction in words or behaviour from banter, a bare glance and an accent-only comment."""
    judgment = await judge(narration, APPEARANCE_QUESTION)
    assert judgment.verdict == expected, judgment
