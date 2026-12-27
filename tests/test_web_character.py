"""Unit tests for ``interfaces.web.views.build_character_info``."""

from __future__ import annotations

from uuid import UUID

import allure

from interfaces.web.views import _SOURCE_WIRE, build_character_info
from knowledge.node import (
    CanonSource,
    KnowledgeNode,
    KnowledgeScope,
    KnowledgeSource,
)
from models.game_state import GameState
from models.inventory import inventory_entries
from models.npc_card import NPCCard
from tests._uuid_helpers import make_uuid

_STORY_BUILDER = "Character info builder"
_FACT_TEXT = "You smashed the clay amphora on the tavern floor."

pytestmark = [
    allure.epic("Player Interfaces"),
    allure.feature("Web UI"),
    allure.story(_STORY_BUILDER),
]


def _add_known_npc(game_state: GameState) -> NPCCard:
    npc = NPCCard(name="Marcus", occupation="legionary", short_descriptor="a stern soldier")
    game_state.npcs[npc.uuid] = npc
    game_state.player.known_npcs.add(npc.uuid)
    return npc


def _add_learned_fact(game_state: GameState, text: str) -> UUID:
    node = KnowledgeNode(
        text=text,
        scope=KnowledgeScope.LOCAL,
        source=KnowledgeSource.PERSONAL_EXPERIENCE,
        canon=CanonSource.SESSION,
    )
    fact_uuid = game_state.knowledge_graph.add_node(node)
    game_state.player.learned_facts.add(fact_uuid)
    return fact_uuid


@allure.title("build_character_info projects the player identity and inventory fields")
def test_builder_projects_identity(game_state: GameState) -> None:
    game_state.player.name = "Aurelia"
    game_state.player.appearance = "A weathered traveller."
    game_state.player.inventory = inventory_entries(["waterskin", "letter of passage"])

    sidebar = build_character_info(game_state)

    assert sidebar.name == "Aurelia"
    assert sidebar.appearance == "A weathered traveller."
    assert sidebar.physical_status == "healthy"
    assert [entry.name for entry in sidebar.inventory] == ["waterskin", "letter of passage"]


@allure.title("build_character_info projects known NPCs as name/occupation/descriptor rows")
def test_builder_projects_known_npcs(game_state: GameState) -> None:
    _add_known_npc(game_state)

    known = build_character_info(game_state).known_npcs

    assert len(known) == 1
    assert known[0].name == "Marcus"
    assert known[0].occupation == "legionary"
    assert known[0].descriptor == "a stern soldier"


@allure.title("build_character_info projects player_event_log verbatim into recent_events")
def test_builder_projects_recent_events(game_state: GameState) -> None:
    game_state.player.player_event_log.append("Met Marcus (legionary)")

    sidebar = build_character_info(game_state)

    assert sidebar.recent_events == ["Met Marcus (legionary)"]


@allure.title("build_character_info projects learned_facts UUIDs into RememberedFact rows")
def test_builder_projects_learned_facts(game_state: GameState) -> None:
    _add_learned_fact(game_state, _FACT_TEXT)

    facts = build_character_info(game_state).learned_facts

    assert len(facts) == 1
    assert facts[0].text == _FACT_TEXT
    assert facts[0].source == "PERSONAL_EXPERIENCE"


@allure.title("build_character_info skips known_npcs UUIDs that no longer resolve to a card")
def test_builder_skips_evicted_npcs(game_state: GameState) -> None:
    game_state.player.known_npcs.add(make_uuid("ghost-uuid-not-in-npcs"))

    assert build_character_info(game_state).known_npcs == []


@allure.title("build_character_info skips learned_facts UUIDs that no longer resolve to a graph node")
def test_builder_skips_missing_facts(game_state: GameState) -> None:
    game_state.player.learned_facts.add(make_uuid("ghost-uuid-not-in-graph"))

    assert build_character_info(game_state).learned_facts == []


@allure.title("build_character_info sorts known_npcs and learned_facts by UUID for a stable payload")
def test_builder_sorts_set_backed_fields_by_uuid(game_state: GameState) -> None:
    first = NPCCard(name="Aulus", occupation="baker", short_descriptor="a flour-dusted baker")
    first.uuid = make_uuid("npc-aaa")
    second = NPCCard(name="Brutus", occupation="guard", short_descriptor="a stern guard")
    second.uuid = make_uuid("npc-bbb")
    game_state.npcs[first.uuid] = first
    game_state.npcs[second.uuid] = second
    game_state.player.known_npcs.update({second.uuid, first.uuid})

    alpha = KnowledgeNode(text="bread is fresh", source=KnowledgeSource.FACT)
    alpha.uuid = make_uuid("fact-aaa")
    beta = KnowledgeNode(text="gates close at dusk", source=KnowledgeSource.FACT)
    beta.uuid = make_uuid("fact-bbb")
    game_state.knowledge_graph.add_node(alpha)
    game_state.knowledge_graph.add_node(beta)
    game_state.player.learned_facts.update({beta.uuid, alpha.uuid})

    sidebar = build_character_info(game_state)

    # Sidebar iterates known_npcs / learned_facts in sorted UUID order, so derive
    # the expected order from the deterministic make_uuid hashes rather than name.
    npc_by_uuid = {first.uuid: first.name, second.uuid: second.name}
    fact_by_uuid = {alpha.uuid: alpha.text, beta.uuid: beta.text}
    expected_npc_names = [npc_by_uuid[uid] for uid in sorted(npc_by_uuid)]
    expected_fact_texts = [fact_by_uuid[uid] for uid in sorted(fact_by_uuid)]
    assert [npc.name for npc in sidebar.known_npcs] == expected_npc_names
    assert [fact.text for fact in sidebar.learned_facts] == expected_fact_texts


@allure.title("_SOURCE_WIRE covers every KnowledgeSource member so new enum values fail fast")
def test_source_wire_is_exhaustive_over_knowledge_source() -> None:
    assert set(_SOURCE_WIRE) == set(KnowledgeSource)


@allure.title("build_character_info returns an empty payload for a fresh GameState")
def test_builder_handles_empty_state(game_state: GameState) -> None:
    sidebar = build_character_info(game_state)

    assert sidebar.name == "Player"
    assert sidebar.known_npcs == []
    assert sidebar.recent_events == []
    assert sidebar.learned_facts == []


@allure.title("Legacy witness transcripts never appear in the player's journal")
def test_legacy_overheard_memory(game_state: GameState) -> None:
    _add_learned_fact(game_state, "[overheard] You overheard the player tell Anna: hello")
    _add_learned_fact(game_state, _FACT_TEXT)
    assert [fact.text for fact in build_character_info(game_state).learned_facts] == [_FACT_TEXT]
