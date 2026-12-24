"""Director long-term memory tests — DialogueHandler + NPC graph registration."""

from __future__ import annotations

from unittest.mock import AsyncMock

import allure
import pytest

from cast.director.dialogue import DialogueHandler
from cast.npc import emotional_memory as em
from knowledge import charge
from knowledge import memory as _km
from knowledge import query as _kq
from knowledge import salience as salience_presets
from models.npc_card import NPCCard
from models.scene import SceneNPC
from tests._cast_helpers import seat_graph_actors
from tests._factories import make_mock_llm_client
from tests.director_helpers import make_director, make_game_state, make_mock_actor, make_uuid

MemoryManager = _km.MemoryManager
KnowledgeQueryEngine = _kq.KnowledgeQueryEngine

_NPC_A = make_uuid("npc-1")
_NPC_B = make_uuid("npc-2")
_FORUM = make_uuid("forum")
_MEMORY_SUMMARY = "Marcus finds the player curious and welcoming."
_RETALIATION_SUMMARY = "Marcus recalls the player shouting insults and striking back."
_DAMNING_STATEMENT = "I killed the duke's son last winter"
_MARCUS = (_NPC_A, "Marcus", "legionary")
_CASSIA = (_NPC_B, "Cassia", "innkeeper")


def _handler(gs, actors: dict, summary: str = _MEMORY_SUMMARY) -> tuple[DialogueHandler, AsyncMock]:
    """Real ``DialogueHandler`` over a real ``MemoryManager`` whose summariser LLM returns ``summary``."""
    memory_llm = make_mock_llm_client(summary)
    return DialogueHandler(gs, actors, MemoryManager(graph=gs.knowledge_graph, llm_client=memory_llm)), memory_llm


def _lunge() -> dict:
    return {"npc_uuid": _NPC_A, "npc_name": "Marcus", "response": "*lunges*"}


def _memories(gs, npc_uuid) -> list:
    return KnowledgeQueryEngine(gs.knowledge_graph).get_memories_held_by(npc_uuid)


def _history(utterance: str, reply: str) -> list[dict[str, str]]:
    return [{"role": "user", "content": utterance}, {"role": "assistant", "content": reply}]


@allure.epic("Memory & Persistence")
@allure.feature("Dialogue routing")
@pytest.mark.asyncio
class TestDialogueHandlerLongTermMemory:
    """After a TALK turn, participating NPCs get queryable long-term memories."""

    @allure.story("Memory summarisation hook")
    @allure.title("handle_dialogue summarises the exchange into a queryable memory for each participating NPC")
    async def test_handle_dialogue_creates_queryable_memory(self):
        gs, _ = seat_graph_actors(_MARCUS)
        handler, memory_llm = _handler(gs, {_NPC_A: make_mock_actor("Hail, traveller.")})

        await handler.handle_dialogue("greetings", ["Marcus"])

        memories = _memories(gs, _NPC_A)
        assert len(memories) == 1
        assert memories[0].text == _MEMORY_SUMMARY
        assert memories[0].salience == pytest.approx(salience_presets.ROUTINE_DIALOGUE)
        memory_llm.send_message.assert_awaited_once()

    @allure.story("Co-witness memory broadcast")
    @allure.title(
        "handle_dialogue gives every non-targeted scene NPC an overheard memory referencing the player's statement "
        "(KER-11)",
    )
    async def test_handle_dialogue_broadcasts_cowitness_memory(self):
        """Regression for KER-11.

        Before the co-witness broadcast, a player who confessed a crime
        to NPC A while NPC B was standing right next to them would find
        NPC B later had *no memory* of the confession — only NPC A was
        in the dialogue work items, and ``_summarize_interactions`` only
        iterated those. This test wires a two-NPC scene, runs a single
        TALK turn aimed at NPC A, and checks that NPC B's personal
        memories come back carrying the player's incriminating text
        without the summariser having been called a second time for
        the bystander.
        """
        gs, _ = seat_graph_actors(_MARCUS, _CASSIA)
        handler, memory_llm = _handler(gs, {_NPC_A: make_mock_actor("I will report this to the prefect.")})

        await handler.handle_dialogue(_DAMNING_STATEMENT, ["Marcus"])

        # Target NPC got the LLM summary, exactly as before.
        target_memories = _memories(gs, _NPC_A)
        assert len(target_memories) == 1
        assert target_memories[0].text == _MEMORY_SUMMARY

        # Co-witness NPC got a queryable memory whose text references the statement,
        # created without touching the LLM summariser.
        cowitness_memories = _memories(gs, _NPC_B)
        assert len(cowitness_memories) == 1
        assert _DAMNING_STATEMENT in cowitness_memories[0].text
        assert "Marcus" in cowitness_memories[0].text
        assert cowitness_memories[0].salience == pytest.approx(salience_presets.OVERHEARD)

        # The co-witness broadcast also surfaces as a learned fact on the
        # player, so the Character sidebar can render the confession the
        # player just made.
        assert len(gs.player.learned_facts) == 1
        fact_node = gs.knowledge_graph.get_node(next(iter(gs.player.learned_facts)))
        assert fact_node is not None
        assert _DAMNING_STATEMENT in fact_node.text

        # LLM is called exactly once — only for the targeted NPC. Co-witness
        # memories are rendered from the raw transcript and do not issue
        # any extra LLM calls.
        memory_llm.send_message.assert_awaited_once()

    @allure.story("Memory summarisation hook")
    @allure.title(
        "handle_dialogue tags the targeted NPC's dialogue summary memory with the current scene's location_id",
    )
    async def test_handle_dialogue_summary_carries_scene_location_id(self):
        """Dialogue summary memories must carry location_id so the location filter applies consistently.

        Regression for the bug where ``_summarize_one`` dropped ``location_id``
        even though sibling memories from ``create_memory_from_event`` set it.
        """
        gs, _ = seat_graph_actors(_MARCUS)
        handler, _ = _handler(gs, {_NPC_A: make_mock_actor("Hail, traveller.")})

        await handler.handle_dialogue("greetings", ["Marcus"])

        memories = _memories(gs, _NPC_A)
        assert len(memories) == 1
        assert memories[0].location_id == _FORUM

    @allure.story("Co-witness memory broadcast")
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "stubs"),
        [
            pytest.param(
                "handle_dialogue with only a targeted NPC creates no extra co-witness nodes "
                "(KER-11 regression baseline)",
                (),
                id="single-target",
            ),
            pytest.param(
                "handle_dialogue skips uninitialised scene NPC stubs when broadcasting co-witness memories (KER-11)",
                (SceneNPC(role="beggar"),),
                id="uninitialised-stub",
            ),
        ],
    )
    async def test_handle_dialogue_adds_only_the_summary_node(self, scenario, stubs):
        """Regression baseline for KER-11.

        With the co-witness broadcast in place, a single-NPC scene must
        not gain any stray nodes or edges just because the new pass
        runs — the pre-KER-11 behaviour is preserved exactly. A freshly-minted
        ``SceneNPC`` stub with no ``uuid`` yet has no graph node, so it must not
        receive a co-witness memory — there is no endpoint for the ``WITNESSED`` edge.
        """
        gs, _ = seat_graph_actors(_MARCUS, stubs=stubs)
        handler, memory_llm = _handler(gs, {_NPC_A: make_mock_actor("Hail, traveller.")})
        nodes_before = len(gs.knowledge_graph.digraph.nodes)

        await handler.handle_dialogue("greetings", ["Marcus"])

        # Exactly one new node was added: the targeted NPC's LLM summary.
        assert len(gs.knowledge_graph.digraph.nodes) - nodes_before == 1
        memories = _memories(gs, _NPC_A)
        assert len(memories) == 1
        assert memories[0].text == _MEMORY_SUMMARY
        memory_llm.send_message.assert_awaited_once()

    @allure.story("Memory summarisation hook")
    @allure.title("handle_dialogue does not call the memory manager when no NPC work items are resolved")
    async def test_handle_dialogue_no_summary_when_no_targets(self):
        memory_manager = AsyncMock(spec=MemoryManager)
        handler = DialogueHandler(make_game_state(), {}, memory_manager)

        dialogue_entries, combat_engaged = await handler.handle_dialogue("look around", ["stranger"])

        assert dialogue_entries == []
        assert combat_engaged == set()
        assert memory_manager.summarize_interactions_batch.call_args[0][0] == []

    @allure.story("Memory summarisation hook")
    @allure.title(
        "summarize_retaliations writes a queryable [retaliation]-tagged memory for the retaliating NPC (KER-12)"
    )
    async def test_summarize_retaliations_creates_queryable_memory(self):
        """Regression for KER-12.

        Without this pass, ``check_retaliation`` fires an Actor call for a
        bystander NPC whose mood flipped, appends the response to the
        turn's dialogue output, and moves on — no graph memory is created.
        On the next encounter ``get_memories_held_by(retaliator)`` returns
        nothing about the fight. This test wires the new
        ``DialogueHandler.summarize_retaliations`` to a real
        ``MemoryManager`` and asserts both (a) the memory exists in the
        graph and (b) the summariser saw a ``[retaliation]``-prefixed log
        so downstream prompts can distinguish provoked combat from
        targeted combat.
        """
        gs, _ = seat_graph_actors(_MARCUS, seated=False)
        handler, memory_llm = _handler(gs, {}, _RETALIATION_SUMMARY)
        retaliation_entries = [
            {
                "npc_uuid": _NPC_A,
                "npc_name": "Marcus",
                "response": "*lunges at you, sword drawn*",
                "is_retaliation": "true",
            },
        ]

        await handler.summarize_retaliations(retaliation_entries, "shout insults at the legionary")

        memories = _memories(gs, _NPC_A)
        assert len(memories) == 1
        assert memories[0].text == _RETALIATION_SUMMARY
        assert memories[0].salience == pytest.approx(salience_presets.RETALIATION)
        memory_llm.send_message.assert_awaited_once()
        sent_messages = memory_llm.send_message.await_args.kwargs["messages"]
        sent_prompt = sent_messages[0].body
        assert "[retaliation]" in sent_prompt
        assert "shout insults" in sent_prompt
        assert "*lunges at you, sword drawn*" in sent_prompt

    @allure.story("Emotional charge stamping")
    @allure.title("summarize_retaliations stamps the retaliation memory with the RETALIATION charge")
    async def test_summarize_retaliations_stamps_retaliation_charge(self):
        """Consumer-seam regression: the persisted retaliation memory must carry
        the RETALIATION charge (not neutral), or the deterministic
        emotional-memory subsystem never sees the grudge it should build.
        """
        gs, _ = seat_graph_actors(_MARCUS, seated=False)
        handler, _ = _handler(gs, {}, _RETALIATION_SUMMARY)

        await handler.summarize_retaliations([_lunge()], "shout insults")

        memory = gs.knowledge_graph.personal_memories_for(_NPC_A)[0]
        assert memory.charge_intensity == pytest.approx(charge.RETALIATION.base_intensity)
        assert memory.charge_category == charge.RETALIATION_CATEGORY
        assert memory.valence == pytest.approx(charge.RETALIATION.base_valence)
        assert memory.subject_id == gs.player.uuid

    @allure.story("Emotional charge stamping")
    @allure.title("A stamped retaliation memory drives relationship drift toward the player")
    async def test_retaliation_memory_drives_relationship_drift(self):
        """Deeper consumer seam: once the retaliation memory is charged, running
        the emotional deriver on the retaliator drifts a negative relationship
        toward the player — proving the charge actually reaches the subsystem.
        """
        gs, (npc,) = seat_graph_actors(_MARCUS, seated=False)
        handler, _ = _handler(gs, {}, _RETALIATION_SUMMARY)

        await handler.summarize_retaliations([_lunge()], "shout insults")
        em.apply_emotional_state(npc, gs.knowledge_graph, gs.game_clock)

        player_rel = [rel for rel in npc.relationships if rel.target_uuid == str(gs.player.uuid)]
        assert len(player_rel) == 1
        assert player_rel[0].intensity < 0

    @allure.story("Memory summarisation hook")
    @allure.title("summarize_retaliations tags the retaliating NPC's memory with the current scene's location_id")
    async def test_summarize_retaliations_carries_scene_location_id(self):
        """Retaliation summaries must carry location_id like targeted dialogue summaries."""
        gs, _ = seat_graph_actors(_MARCUS)
        handler, _ = _handler(gs, {}, _RETALIATION_SUMMARY)

        await handler.summarize_retaliations([_lunge()], "shout insults")

        memories = _memories(gs, _NPC_A)
        assert len(memories) == 1
        assert memories[0].location_id == _FORUM

    @allure.story("Memory summarisation hook")
    @allure.title("summarize_retaliations skips entries missing an npc_uuid without hitting the summariser")
    async def test_summarize_retaliations_skips_entries_without_uuid(self):
        memory_manager = AsyncMock(spec=MemoryManager)
        handler = DialogueHandler(make_game_state(), {}, memory_manager)

        await handler.summarize_retaliations([], "shout")
        await handler.summarize_retaliations([{"npc_name": "Ghost", "response": "..."}], "shout")

        memory_manager.summarize_interactions_batch.assert_awaited()
        # Both calls must feed an empty pair list — there are no retaliators with a uuid.
        for call in memory_manager.summarize_interactions_batch.await_args_list:
            assert call.args[0] == []


@allure.epic("Narrative Delivery")
@allure.feature("Dialogue routing")
class TestDialogueHandlerEntryProduction:
    """``handle_dialogue`` must populate ``DialogueEntry.npc_uuid`` from
    the NPC card. The Narrator gates player-facing names on that uuid;
    a producer that drops it would silently leak proper names while
    every Narrator unit test (which sets uuids directly) keeps passing.
    """

    @allure.story("Producer handoff")
    @allure.title("DialogueHandler.handle_dialogue stamps each entry with the speaker NPC's uuid")
    @pytest.mark.asyncio
    async def test_handle_dialogue_entries_carry_npc_uuid(self):
        gs, _ = seat_graph_actors(_MARCUS)
        handler, _ = _handler(gs, {_NPC_A: make_mock_actor("Hail, traveller.")})

        entries, _ = await handler.handle_dialogue("greetings", ["Marcus"])

        assert len(entries) == 1
        assert entries[0]["npc_name"] == "Marcus"
        assert entries[0]["npc_uuid"] == _NPC_A


@allure.epic("Memory & Persistence")
@allure.feature("NPC conversation history")
@allure.story("Conversation history append")
@pytest.mark.asyncio
class TestDialogueHandlerConversationHistory:
    """After a TALK turn, the targeted NPC's ``conversation_history`` grows (KER-37)."""

    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "occupation", "seed", "exchange", "is_aggressive"),
        [
            pytest.param(
                "handle_dialogue appends one user/assistant pair to a freshly initialised NPC",
                "legionary",
                [],
                ("greetings", "Hail, traveller."),
                False,
                id="fresh",
            ),
            pytest.param(
                "handle_dialogue extends a pre-seeded conversation_history without replacing it",
                "baker",
                _history("Tell me how business is, Marcus.", "Terrible, friend."),
                ("How is business today?", "Still terrible, friend."),
                False,
                id="pre-seeded",
            ),
            # Pins the design choice from KER-37 — the persisted history records what the
            # player *said*, not the contest-decorated prompt the Actor LLM consumes. A
            # future refactor that swaps ``player_action`` for the work-item ``action_text``
            # would leak ``[DICE ROLL: …]`` blobs into JSONB; this case catches that.
            pytest.param(
                "handle_dialogue persists the bare player utterance, not the dice-wrapped action_text",
                "legionary",
                [],
                ("shove him", "*draws sword*"),
                True,
                id="aggressive-bare-utterance",
            ),
        ],
    )
    async def test_handle_dialogue_appends_history(self, scenario, occupation, seed, exchange, is_aggressive):
        utterance, reply = exchange
        gs, (npc,) = seat_graph_actors((_NPC_A, "Marcus", occupation))
        npc.conversation_history = list(seed)
        handler, _ = _handler(gs, {_NPC_A: make_mock_actor(reply)})

        await handler.handle_dialogue(utterance, ["Marcus"], is_aggressive=is_aggressive)

        assert npc.conversation_history == [*seed, *_history(utterance, reply)]

    @allure.title("handle_dialogue appends per NPC independently when multiple targets share a turn")
    async def test_handle_dialogue_appends_per_npc_independently(self):
        gs, (npc_a, npc_b) = seat_graph_actors(_MARCUS, _CASSIA)
        actors = {_NPC_A: make_mock_actor("Marcus speaks."), _NPC_B: make_mock_actor("Cassia speaks.")}
        handler, _ = _handler(gs, actors)

        await handler.handle_dialogue("hello both", ["Marcus", "Cassia"])

        assert npc_a.conversation_history == _history("hello both", "Marcus speaks.")
        assert npc_b.conversation_history == _history("hello both", "Cassia speaks.")


@allure.epic("NPC Interaction")
@allure.feature("Director registration")
class TestDirectorRegistersNpcGraphNode:
    @allure.story("NPC graph registration")
    @allure.title("_register_new_npc adds the NPC uuid as a node to the knowledge graph")
    def test_register_new_npc_adds_graph_node(self):
        gs = make_game_state()
        director = make_director(game_state=gs)
        npc = NPCCard(name="Blacksmith", occupation="smith")
        npc.uuid = "smith-1"

        director._register_new_npc(npc)

        assert "smith-1" in gs.knowledge_graph.digraph.nodes
        # Actor is registered and can be looked up.
        assert "smith-1" in director._actors


@allure.epic("NPC short-term memory")
@allure.feature("Scene-log producer wiring")
class TestHandleDialogueSceneLogWiring:
    """G3 — handle_dialogue must invoke the scene-log recorder.

    ``_record_dialogue_in_scene_log`` is unit-tested in isolation, but
    no test proved ``handle_dialogue`` actually calls it. Without this,
    a refactor dropping the call leaves the helper test green while NPC
    dialogue silently stops reaching scene-end consolidation.
    """

    @allure.story("Scene-log wiring")
    @allure.title("handle_dialogue appends the NPC's reply to scene_action_log, attributed to that NPC")
    @pytest.mark.asyncio
    async def test_handle_dialogue_records_reply_in_scene_log(self):
        gs, _ = seat_graph_actors(_MARCUS)
        handler, _ = _handler(gs, {_NPC_A: make_mock_actor("Well met, traveller.")})

        await handler.handle_dialogue("greetings", ["Marcus"])

        npc_entries = [entry for entry in gs.scene_action_log if entry.actor_uuid == _NPC_A]
        assert len(npc_entries) == 1
        assert npc_entries[0].action_type == "TALK"
        assert npc_entries[0].description == "Well met, traveller."
