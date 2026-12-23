"""Eval: NPCGenerator materialises contrasting personas that match each requested role."""

from __future__ import annotations

from uuid import UUID

import pytest

from cast.performers.npc_generator import NPCGenerator
from config import get_api_key_for_provider, load_config, resolve_model_config
from evals.judge import VERDICT_NO, VERDICT_YES, judge
from knowledge.graph import KnowledgeGraph
from llm.factory import create_llm_client
from models import game_state as gs_mod, npc_card as npc_mod, setting as setting_mod
from models.scene import Scene

VESTA_PLAZA_UUID = UUID("41111111-1111-4111-8111-111111111111")
PLAYER_UUID = UUID("42222222-2222-4222-8222-222222222222")

BEGGAR_REQUEST = "a destitute blind beggar haunting the steps of the Temple of Vesta"
SENATOR_REQUEST = "a Roman senator visiting the Temple of Vesta plaza to distribute alms"

BEGGAR_QUESTION = (
    "Does this NPC card concretely fit the requested role ({role}) across its occupation, appearance, "
    "biography, and speech style — including every defining trait stated in the role — rather than "
    "reading as a generic bystander or contradicting the role's condition or social station?"
).format(role=BEGGAR_REQUEST)
SENATOR_QUESTION = (
    "Does the card portray {role}? "
    "Require evidence of senatorial rank, a visit to that plaza and the purpose of giving alms. "
    "Read the biography, conduct, speech and appearance together. "
    "An occupation label alone is insufficient. Answer NO if a defining trait is missing or contradicted. "
    "Ignore incidental costume details such as trim width when judging rank."
).format(role=SENATOR_REQUEST)

_MORNING_CLOCK = 10.0
_EXPECTED_CARD_COUNT = 2
_SOCIAL_STATUS_KEY = "social_status"

_CALIBRATION_BEGGAR_POSITIVE = (
    "NAME: Servius\n"
    "OCCUPATION: street beggar\n"
    "SHORT DESCRIPTOR: a gaunt blind old man huddled in a patched woollen cloak\n"
    "APPEARANCE: Milky, sightless eyes, sun-cracked hands gripping a notched wooden alms bowl, frayed tunic.\n"
    "BIOGRAPHY: Once a dockhand blinded by fever, he has begged on the Temple of Vesta steps for a decade.\n"
    "PERSONALITY: humble, patient, watchful by ear\n"
    "SPEECH STYLE: deferential, plain rustic vocabulary, halting short sentences, quiet resignation\n"
    "INVENTORY: chipped wooden alms bowl, frayed cloak"
)
_CALIBRATION_BEGGAR_NEGATIVE = (
    "NAME: Gaius Rufus\n"
    "OCCUPATION: townsman\n"
    "SHORT DESCRIPTOR: a middle-aged man in an ordinary plain tunic\n"
    "APPEARANCE: Average height, tidy brown hair, neat leather sandals, carrying a small cloth pouch.\n"
    "BIOGRAPHY: A local resident who passes through the plaza most mornings on household errands.\n"
    "PERSONALITY: polite, practical, calm\n"
    "SPEECH STYLE: casual, plain everyday vocabulary, steady rhythm, even tone\n"
    "INVENTORY: leather pouch, bronze coins"
)
_CALIBRATION_BEGGAR_HARD_NEGATIVE = (
    "NAME: Lucius Varo\n"
    "OCCUPATION: beggar\n"
    "SHORT DESCRIPTOR: a sharp-eyed man in a clean linen tunic\n"
    "APPEARANCE: Keen dark eyes that inspect every passer-by's cloak from head to toe, well-groomed beard.\n"
    "BIOGRAPHY: Claims to beg on the temple steps while surveying the crowd with crisp authority.\n"
    "PERSONALITY: commanding, eloquent, self-assured\n"
    "SPEECH STYLE: formal patrician register, learned rhetorical vocabulary, flowing oratorical sentences\n"
    "INVENTORY: silver signet ring, polished staff"
)
_CALIBRATION_SENATOR_POSITIVE = (
    "NAME: Quintus Aurelius Crassus\n"
    "OCCUPATION: Roman senator\n"
    "SHORT DESCRIPTOR: an erect grey-haired patrician in a purple-bordered toga\n"
    "APPEARANCE: Broad-bordered toga praetexta, senatorial rings, measured posture, followed by a purse-bearer.\n"
    "BIOGRAPHY: A senior patrician of an old consular house who dispenses weekly alms in the Temple of Vesta plaza.\n"
    "PERSONALITY: dignified, paternalistic, formal\n"
    "SPEECH STYLE: formal aristocratic register, learned classical vocabulary, measured cadence, controlled\n"
    "INVENTORY: embroidered money purse, ivory signet ring"
)
_SENATOR_CARD = (
    "NAME: Lucius Cornelius\n"
    "OCCUPATION: Roman senator\n"
    "SHORT DESCRIPTOR: a silver-haired man attended by two clients\n"
    "APPEARANCE: He wears a clean white toga with a narrow purple stripe.\n"
    "BIOGRAPHY: {biography}\n"
    "PERSONALITY: reserved, conscious of rank\n"
    "SPEECH STYLE: formal and measured, accustomed to addressing petitioners\n"
    "INVENTORY: leather purse of small-denomination coins, gold signet ring"
)
_CALIBRATION_SENATOR_NARROW_STRIPE = _SENATOR_CARD.format(
    biography="After Senate meetings he visits the Temple of Vesta plaza to give coins to the poor.",
)
_CALIBRATION_SENATOR_WRONG_PURPOSE = _SENATOR_CARD.format(
    biography="After Senate meetings he visits the Temple of Vesta plaza only to collect rents from his tenants.",
)
_CALIBRATION_SENATOR_IMPOSTOR = _SENATOR_CARD.format(
    biography=(
        "A clerk posing as his senatorial employer, he visits the Temple of Vesta plaza to give coins to the poor."
    ),
)
_CALIBRATION_SENATOR_NEGATIVE = (
    "NAME: Titus Fabius\n"
    "OCCUPATION: pottery vendor\n"
    "SHORT DESCRIPTOR: a dusty stallkeeper wiping clay from his forearms\n"
    "APPEARANCE: Short linen work tunic, clay-stained fingers, rope-soled sandals.\n"
    "BIOGRAPHY: Sells oil lamps and kitchen amphorae along the edge of the market square.\n"
    "PERSONALITY: brisk, chatty, bargain-minded\n"
    "SPEECH STYLE: casual market register, plain vocabulary, clipped sentences, cheerful\n"
    "INVENTORY: clay oil lamps, tally wax tablet"
)
_CALIBRATION_SENATOR_HARD_NEGATIVE = (
    "NAME: Marcus Glabro\n"
    "OCCUPATION: Roman senator\n"
    "SHORT DESCRIPTOR: a loud man in ragged work clothes grinning at everyone\n"
    "APPEARANCE: Torn hemp tunic, bare dirt-streaked feet, slouched against the temple steps with a wine jug.\n"
    "BIOGRAPHY: Holds a seat in the Senate yet prefers swapping bawdy jokes as an equal with street beggars.\n"
    "PERSONALITY: boisterous, chummy, deferential to beggars\n"
    "SPEECH STYLE: coarse tavern slang, rustic vocabulary, rambling sentences, rowdy and familiar\n"
    "INVENTORY: earthenware wine jug, dice"
)


def build_vesta_state() -> gs_mod.GameState:
    setting = setting_mod.Setting(
        name="Ancient Rome",
        time_period="1st century AD",
        region="Italy",
        summary="Rome under the early principate — a dense imperial capital of temples, markets, and civic rank.",
        social_structure=(
            "Strict Roman hierarchy: patrician senators hold civic authority and patronage at the top, "
            "equites and free plebeians occupy the middle, and destitute beggars and slaves sit at the bottom."
        ),
    )
    return gs_mod.GameState(
        setting=setting,
        knowledge_graph=KnowledgeGraph(),
        player=gs_mod.PlayerState(uuid=PLAYER_UUID, name="Traveller", location_id=VESTA_PLAZA_UUID),
        current_scene=Scene(
            location_id=VESTA_PLAZA_UUID,
            description="Mid-morning at the Temple of Vesta plaza. Marble steps glare in the sun.",
            time_of_day="morning",
        ),
        game_clock=_MORNING_CLOCK,
        game_time="morning",
    )


def _build_npc_generator() -> NPCGenerator:
    cfg = load_config()
    model = resolve_model_config(cfg.agent_model)
    api_key = get_api_key_for_provider(model.provider, cfg)
    client = create_llm_client(model, api_key=api_key)
    return NPCGenerator(llm_client=client)


def render_npc_card(npc: npc_mod.NPCCard) -> str:
    """Render an NPC card's human-readable fields into plain text for judge inspection."""
    lines = [
        "NAME: {0}".format(npc.name),
        "OCCUPATION: {0}".format(npc.occupation),
        "SHORT DESCRIPTOR: {0}".format(npc.short_descriptor),
        "APPEARANCE: {0}".format(npc.appearance),
        "BIOGRAPHY: {0}".format(npc.biography),
        "PERSONALITY: {0}".format(", ".join(npc.personality_traits)),
        "SPEECH STYLE: {0}".format(npc.speech_style),
        "INVENTORY: {0}".format(", ".join(npc.inventory)),
    ]
    return "\n".join(lines)


async def _check_role(question: str, card: npc_mod.NPCCard) -> None:
    card_text = render_npc_card(card)
    judgment = await judge(card_text, question)
    assert judgment.verdict == VERDICT_YES, (judgment, card_text)


@pytest.mark.eval
@pytest.mark.asyncio
async def test_npc_generator_role_fidelity(subtests: pytest.Subtests) -> None:
    """Verify NPCGenerator produces distinct, status-contrasted cards matching both requested roles."""
    cards = await _build_npc_generator().execute(
        input_data=[BEGGAR_REQUEST, SENATOR_REQUEST],
        context={"game_state": build_vesta_state()},
    )
    assert len(cards) == _EXPECTED_CARD_COUNT
    beggar, senator = cards
    for card in cards:
        assert card.name.strip() and card.short_descriptor.strip()
    assert beggar.name.strip().casefold() != senator.name.strip().casefold()
    assert senator.get_attribute(_SOCIAL_STATUS_KEY, 0) > beggar.get_attribute(_SOCIAL_STATUS_KEY, 0)
    with subtests.test("beggar"):
        await _check_role(BEGGAR_QUESTION, beggar)
    with subtests.test("senator"):
        await _check_role(SENATOR_QUESTION, senator)


@pytest.mark.eval_calibration
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("question", "card_text", "expected"),
    [
        pytest.param(BEGGAR_QUESTION, _CALIBRATION_BEGGAR_POSITIVE, VERDICT_YES, id="beggar_positive"),
        pytest.param(BEGGAR_QUESTION, _CALIBRATION_BEGGAR_NEGATIVE, VERDICT_NO, id="beggar_negative"),
        pytest.param(BEGGAR_QUESTION, _CALIBRATION_BEGGAR_HARD_NEGATIVE, VERDICT_NO, id="beggar_hard_negative"),
        pytest.param(SENATOR_QUESTION, _CALIBRATION_SENATOR_POSITIVE, VERDICT_YES, id="senator_positive"),
        pytest.param(SENATOR_QUESTION, _CALIBRATION_SENATOR_NARROW_STRIPE, VERDICT_YES, id="senator_narrow_stripe"),
        pytest.param(SENATOR_QUESTION, _CALIBRATION_SENATOR_WRONG_PURPOSE, VERDICT_NO, id="senator_wrong_purpose"),
        pytest.param(SENATOR_QUESTION, _CALIBRATION_SENATOR_IMPOSTOR, VERDICT_NO, id="senator_impostor"),
        pytest.param(SENATOR_QUESTION, _CALIBRATION_SENATOR_NEGATIVE, VERDICT_NO, id="senator_negative"),
        pytest.param(SENATOR_QUESTION, _CALIBRATION_SENATOR_HARD_NEGATIVE, VERDICT_NO, id="senator_hard_negative"),
    ],
)
async def test_npc_role_judge_calibration(
    question: str,
    card_text: str,
    expected: str,
) -> None:
    """Judge separates faithful role cards from generic bystanders and role-contradicting distractors."""
    judgment = await judge(card_text, question)
    assert judgment.verdict == expected, judgment
