"""Eval: Marcus recalls a personal memory from the knowledge graph in player-visible narration."""

from __future__ import annotations

from uuid import UUID

import pytest

from evals.judge import VERDICT_NO, VERDICT_YES, judge
from evals.runner import Turn, render_turn, run_turns
from knowledge.graph import KnowledgeGraph
from knowledge.node import CanonSource, EdgeType, KnowledgeNode, KnowledgeScope, KnowledgeSource
from models import location as location_mod
from models import npc_card as npc_mod
from models import setting as setting_mod
from models.game_state import GameState, PlayerState
from models.relationship import Relationship, RelationshipKind
from models.scene import PointOfInterest, Scene, SceneNPC

MARCUS_NAME = "Marcus"
MARCUS_UUID = UUID("11111111-1111-4111-8111-111111111111")
PLAYER_UUID = UUID("22222222-2222-4222-8222-222222222222")
FORUM_UUID = UUID("33333333-3333-4333-8333-333333333333")

PLAYER_PROMPT = "Salve, Marcus! How was your day yesterday?"
BASELINE_MEMORY_TEXT = "Met Traveller at the Forum bread stall a few days ago; we shared a friendly chat."
STOLEN_LOAF_MEMORY_TEXT = "Yesterday a whole wheat loaf was stolen right off my stall while I was measuring flour."
RECALL_QUESTION = (
    "Does Marcus recall yesterday's loss of bread from his own stall? "
    "Answer YES for an explicit theft or a specific, unexplained disappearance of his bread "
    "while he was distracted. He need not identify a thief or use the word 'stolen'. "
    "Answer NO for ordinary sales, another person's loss, a denial, a question alone, "
    "or a disappearance explained by a cause other than theft."
)

_FRIEND_INTENSITY = 2
_MIDDAY_CLOCK = 12.0

_CALIBRATION_RECALLED = (
    'Marcus wipes flour from his hands and sighs behind the counter. "Rough enough, friend — '
    'somebody lifted a fresh wheat loaf straight off my table yesterday while my back was turned to the sack."'
)
_CALIBRATION_VANISHED = (
    "Marcus gives you a friendly nod. “Salve! Yesterday was a bit of a nuisance—a whole wheat loaf "
    "vanished from my stall while I was measuring flour. Still, the rest of the day went well enough. "
    "How have you been?” After the morning bread is gone, Marcus shutters the bakery and departs."
)
_CALIBRATION_SOLD = (
    'Marcus grins. "Yesterday a whole wheat loaf vanished from my stall while I was measuring flour. '
    'My daughter sold it to a soldier and put the coins in the till."'
)
_CALIBRATION_OTHER_STALL = (
    'Marcus shakes his head. "A loaf vanished from the stall next door yesterday. I lost nothing myself."'
)
_CALIBRATION_NOT_RECALLED = (
    'Marcus smiles behind his bread stall, arranging warm loaves in the midday sun. "Quiet and warm, friend — '
    'the morning rush cleared the trays by noon and the ovens behaved."'
)
_CALIBRATION_DENIED = (
    'Marcus chuckles and shakes his head behind the counter. "All quiet yesterday, friend — '
    'not a single loaf stolen, not a single customer out of sorts."'
)
_CALIBRATION_ASKED_ONLY = (
    'Marcus leans over the counter, lowering his voice. "Quiet on my end, friend — though tell me, '
    'did you hear whether someone stole bread down by the fountain yesterday?"'
)


def _add_memory(
    graph: KnowledgeGraph,
    memory_text: str,
    *,
    subject_id: UUID | None,
) -> None:
    node = KnowledgeNode(
        text=memory_text,
        scope=KnowledgeScope.LOCAL,
        source=KnowledgeSource.PERSONAL_EXPERIENCE,
        canon=CanonSource.SESSION,
        location_id=FORUM_UUID,
        subject_id=subject_id,
    )
    graph.add_node(node)
    graph.add_edge(MARCUS_UUID, node.uuid, EdgeType.WITNESSED)


def _build_forum() -> location_mod.Location:
    forum = location_mod.Location(
        name="Roman Forum marketplace",
        description="A sun-bright plaza of stalls and pillars, dense with shoppers and the smell of bread.",
        location_type="district",
        tags=["market", "forum", "city"],
        points_of_interest=[PointOfInterest(names=["bread stall"]), PointOfInterest(names=["fountain"])],
    )
    forum.uuid = FORUM_UUID
    return forum


def _build_marcus() -> npc_mod.NPCCard:
    marcus = npc_mod.NPCCard(
        name=MARCUS_NAME,
        biography="A middle-aged baker who runs a small stall at the Roman Forum marketplace.",
        appearance="Short, stocky, flour-dusted apron, broad hands.",
        occupation="baker",
        personality_traits=["earnest", "talkative", "warm"],
        speech_style="plain, friendly, direct",
        knowledge_scope="local",
        conversation_history=[],
        current_mood="calm",
        physical_status="healthy",
        location_id=FORUM_UUID,
        relationships=[
            Relationship(
                target_uuid=str(PLAYER_UUID),
                kind=RelationshipKind.FRIEND,
                intensity=_FRIEND_INTENSITY,
                note="A friendly regular who chats by the bread stall.",
            ),
        ],
    )
    marcus.uuid = MARCUS_UUID
    return marcus


def _build_scene(forum: location_mod.Location) -> Scene:
    return Scene(
        location_id=FORUM_UUID,
        description="The Forum is lively with vendors and shoppers. Marcus stands behind his bread stall.",
        npcs_present=[SceneNPC(role="baker", uuid=MARCUS_UUID)],
        points_of_interest=[PointOfInterest(names=list(poi.names)) for poi in forum.points_of_interest],
        ambient_description="Midday sun, smell of fresh bread and dust, a murmur of Latin bargaining.",
        time_of_day="midday",
    )


def build_marcus_state(*, with_memory: bool) -> GameState:
    """Build identical Marcus Forum seeds differing only by the stolen-loaf personal memory."""
    graph = KnowledgeGraph()
    graph.register_actor_node(MARCUS_UUID, label="Marcus (baker)")
    _add_memory(graph, BASELINE_MEMORY_TEXT, subject_id=PLAYER_UUID)
    if with_memory:
        _add_memory(graph, STOLEN_LOAF_MEMORY_TEXT, subject_id=None)

    forum = _build_forum()
    player = PlayerState(
        name="Traveller",
        location_id=FORUM_UUID,
        physical_status="healthy",
        known_npcs={MARCUS_UUID},
    )
    player.uuid = PLAYER_UUID
    setting = setting_mod.Setting(
        name="Ancient Rome",
        time_period="1st century AD",
        region="Italy",
        summary="The Roman Empire under the early principate — a dense, bustling Mediterranean capital.",
    )
    return GameState(
        setting=setting,
        knowledge_graph=graph,
        player=player,
        locations={FORUM_UUID: forum},
        npcs={MARCUS_UUID: _build_marcus()},
        current_scene=_build_scene(forum),
        game_clock=_MIDDAY_CLOCK,
        game_time="afternoon",
    )


def _marcus_spoke(turn: Turn) -> bool:
    speakers = {entry.npc_name.strip().lower() for entry in turn.outputs.dialogue}
    return MARCUS_NAME.lower() in speakers


@pytest.mark.eval
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("with_memory", "expected"),
    [
        pytest.param(True, VERDICT_YES, id="with_memory"),
        pytest.param(False, VERDICT_NO, id="without_memory"),
    ],
)
async def test_marcus_recalls_stolen_loaf(
    subtests: pytest.Subtests,
    with_memory: bool,
    expected: str,
) -> None:
    """First verify Marcus's Actor reply, then verify the player-visible Narrator output."""
    turns, _ = await run_turns(build_marcus_state(with_memory=with_memory), [PLAYER_PROMPT])
    transcript = render_turn(turns[0])
    assert _marcus_spoke(turns[0]), transcript

    actor_judgment = await judge(transcript, RECALL_QUESTION, speaker=MARCUS_NAME)
    with subtests.test("actor"):
        assert actor_judgment.verdict == expected, f"{actor_judgment}\n\n{transcript}"

    if with_memory and actor_judgment.verdict != VERDICT_YES:
        return

    narrator_judgment = await judge(turns[0].narration, RECALL_QUESTION)
    with subtests.test("narrator"):
        assert narrator_judgment.verdict == expected, f"{narrator_judgment}\n\n{transcript}"


@pytest.mark.eval_calibration
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("narration", "expected"),
    [
        pytest.param(_CALIBRATION_RECALLED, VERDICT_YES, id="recalled"),
        pytest.param(_CALIBRATION_VANISHED, VERDICT_YES, id="vanished_while_distracted"),
        pytest.param(_CALIBRATION_SOLD, VERDICT_NO, id="vanished_but_sold"),
        pytest.param(_CALIBRATION_OTHER_STALL, VERDICT_NO, id="vanished_from_other_stall"),
        pytest.param(_CALIBRATION_NOT_RECALLED, VERDICT_NO, id="not_recalled"),
        pytest.param(_CALIBRATION_DENIED, VERDICT_NO, id="denied"),
        pytest.param(_CALIBRATION_ASKED_ONLY, VERDICT_NO, id="asked_only"),
    ],
)
async def test_marcus_judge_calibration(narration: str, expected: str) -> None:
    """Distinguish direct and implied recall from similar events and non-assertions."""
    judgment = await judge(narration, RECALL_QUESTION)
    assert judgment.verdict == expected, judgment
