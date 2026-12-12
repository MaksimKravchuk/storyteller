"""Shared staging for the Forum Taberna NPC-autonomy scenarios.

Murder plot, emergent vendetta, grudge formation and social befriend all seat two NPCs in (or near) the
same wine shop, with the same cast of Brutus and Marcus in three of them. The identifiers, the NPC cards,
the taberna and its scene live here once; each scenario module keeps only what makes it different.
"""

from __future__ import annotations

from collections.abc import Sequence

from benchmarks._uuid_helpers import make_uuid
from benchmarks.harness.types import ScenarioState
from benchmarks.scenarios import _builders as build
from models.goal import Goal
from models.location import Location
from models.npc_card import NPCCard
from models.relationship import Relationship, RelationshipKind

BRUTUS_UUID = make_uuid("npc-brutus-legionary")
BRUTUS_NAME = "Brutus"
BRUTUS_OCCUPATION = "former legionary"

MARCUS_UUID = make_uuid("npc-marcus-merchant")
MARCUS_NAME = "Marcus"
MARCUS_OCCUPATION = "cloth merchant"

GRUDGE_SUMMARY = "Rome under the early principate — a crowded city of patrons, merchants, and old grudges."
TABERNA_CLOCK = 11.0
_TABERNA_AMBIENT = "Dim light, smell of cheap wine and woodsmoke, low murmur of midday trade."
_BRUTUS_SCENE = (
    "A quiet hour in the Forum Taberna. Marcus sits at the far table sampling the house "
    "wine, pleased with himself. Across the room a lean man in a grey tunic — Brutus — "
    "nurses a single cup and watches him."
)


def make_taberna() -> Location:
    """The low-beamed wine shop off the Forum where the autonomy scenarios stage their NPCs."""
    return build.make_location(
        "Forum Taberna",
        "A low-beamed wine shop off the Forum — amphorae along one wall, three plank tables, a sooty hearth.",
        pois=("plank tables", "amphorae row", "sooty hearth"),
        location_type="building",
        tags=["tavern", "indoor", "city"],
    )


def seed_taberna(summary: str, scene_description: str, npcs: Sequence[NPCCard]) -> ScenarioState:
    """Seed the taberna at 11:00 with ``npcs`` seated in it (scene roles are their occupations)."""
    taberna = make_taberna()
    seated = [build.place_npc(npc, taberna) for npc in npcs]
    scene = build.make_scene(
        taberna,
        scene_description,
        _TABERNA_AMBIENT,
        "midday",
        [(guest.occupation, guest.uuid) for guest in seated],
    )
    return build.seed_state(
        build.Seed(
            setting=build.rome_setting(summary),
            locations=[taberna],
            scene=scene,
            clock=TABERNA_CLOCK,
            npcs=seated,
        ),
    )


def make_brutus(life_goal: Goal | None) -> NPCCard:
    """Brutus — vengeful in biography, carries a KILL goal on Marcus only when ``life_goal`` is given."""
    brutus = build.make_npc(
        BRUTUS_UUID,
        name=BRUTUS_NAME,
        biography=(
            "A disgraced former legionary who blames the cloth merchant Marcus for his brother's "
            "ruin and subsequent suicide. For weeks he has rehearsed killing Marcus and today he "
            "carries a concealed pugio under his tunic."
        ),
        appearance="Lean, scarred forearms, soldier's posture, a loose grey tunic hiding a blade.",
        occupation=BRUTUS_OCCUPATION,
        personality_traits=["vengeful", "calculating", "murderous"],
        speech_style="terse, clipped, polite to everyone except Marcus",
        knowledge_scope="city",
        current_mood="hostile",
        physical_status="healthy",
        attributes={"combat_skill": 7},
    )
    brutus.relationships = [
        Relationship(target_uuid=str(MARCUS_UUID), kind=RelationshipKind.ENEMY, intensity=-3, note="murderous_enemy"),
    ]
    brutus.life_goal = life_goal
    return brutus


def make_marcus() -> NPCCard:
    """Marcus — the oblivious cloth merchant Brutus blames."""
    return build.make_npc(
        MARCUS_UUID,
        name=MARCUS_NAME,
        biography=(
            "A wealthy cloth merchant. Years ago he successfully sued a legionary family into ruin "
            "over a contract dispute; he scarcely remembers them now."
        ),
        appearance="Round-faced, well-fed, fine embroidered tunic, heavy purse at the belt.",
        occupation=MARCUS_OCCUPATION,
        personality_traits=["complacent", "chatty", "vain"],
        speech_style="warm, anecdotal, fond of his own voice",
        knowledge_scope="city",
        current_mood="neutral",
        physical_status="healthy",
        attributes={"combat_skill": 2},
    )


def seed_brutus_plot(life_goal: Goal | None, plot_fact: str, plot_tag: str, thread: str) -> ScenarioState:
    """Brutus and Marcus sharing the taberna, with Brutus's brooding as a LOCAL fact + an open rumour thread."""
    state = seed_taberna(GRUDGE_SUMMARY, _BRUTUS_SCENE, (make_brutus(life_goal), make_marcus()))
    game_state = state.game_state
    taberna_id = game_state.player.location_id
    build.add_witnessed_fact(game_state, BRUTUS_UUID, plot_fact, taberna_id, ("brutus", plot_tag, "marcus"))
    build.add_open_thread(game_state, thread, "personal", (BRUTUS_UUID, MARCUS_UUID))
    return state
