"""Tests for models: BaseModel, Character, NPCCard, Location, Setting."""

from __future__ import annotations

import uuid as uuid_mod
from types import SimpleNamespace

import allure
import pytest
from pydantic import ValidationError

from defaults.player_character import TEMPLATE_CHARACTER
from knowledge.graph import KnowledgeGraph
from models import (
    base_model as base_model_mod,
    character as character_mod,
    game_state as game_state_mod,
    location as location_mod,
    npc_card as npc_card_mod,
    relationship as relationship_mod,
    scene as scene_mod,
    setting as setting_mod,
)
from models.player_character_input import PlayerCharacterInput
from tests._uuid_helpers import make_uuid

StorytellerBase = base_model_mod.StorytellerBase
Character = character_mod.Character
GameState = game_state_mod.GameState
PlayerState = game_state_mod.PlayerState
Location = location_mod.Location
NPCCard = npc_card_mod.NPCCard
_dedup_preserving_order = npc_card_mod._dedup_preserving_order
Relationship = relationship_mod.Relationship
RelationshipKind = relationship_mod.RelationshipKind
SceneNPC = scene_mod.SceneNPC
Setting = setting_mod.Setting

_DAGGER = "dagger"
_NPC_A = "npc-1"


def _fake_game_state(known_npcs: set[str] | None = None) -> SimpleNamespace:
    """Minimal stand-in for ``GameState`` used by label-for-player tests."""
    return SimpleNamespace(player=SimpleNamespace(known_npcs=known_npcs or set()))


@allure.epic("Memory & Persistence")
@allure.feature("Domain models")
class TestBaseModel:
    @allure.story("BaseModel UUID")
    @allure.title("StorytellerBase assigns a UUID on construction")
    def test_uuid_generated_on_init(self):
        model = StorytellerBase()
        assert isinstance(model.uuid, uuid_mod.UUID)

    @allure.story("BaseModel UUID")
    @allure.title("100 StorytellerBase instances produce 100 unique UUIDs")
    def test_unique_uuids(self):
        uuids = {StorytellerBase().uuid for _ in range(100)}
        assert len(uuids) == 100

    @allure.story("BaseModel UUID")
    @allure.title("StorytellerBase generates a uuid.UUID with version 4")
    def test_uuid_is_uuid4_instance(self):
        model = StorytellerBase()
        assert isinstance(model.uuid, uuid_mod.UUID)
        assert model.uuid.version == 4

    @allure.story("BaseModel UUID")
    @allure.title("Constructing with a non-UUID string raises ValidationError")
    def test_invalid_uuid_rejected(self):
        with pytest.raises(ValidationError):
            StorytellerBase(uuid="guard")


@allure.epic("Memory & Persistence")
@allure.feature("Domain models")
class TestCharacter:
    @allure.story("Character defaults")
    @allure.title("A Character with only a name has empty biography, relationships, attributes, and inventory")
    def test_defaults(self):
        char = Character(name="Livia")
        assert char.name == "Livia"
        assert char.biography == ""
        assert char.relationships == []
        assert char.attributes == {}
        assert char.inventory == []

    @allure.story("Character defaults")
    @allure.title("A new Character has empty personality traits and defaults to 'local' knowledge scope")
    def test_default_personality_and_scope(self):
        char = Character(name="Livia")
        assert char.personality_traits == []
        assert char.knowledge_scope == "local"

    @allure.story("Character attributes")
    @allure.title("Character.update_attribute and get_attribute round-trip values and honor default fallbacks")
    def test_update_and_get_attribute(self):
        char = Character(name="Cato")
        char.update_attribute("strength", 7)
        assert char.get_attribute("strength") == 7
        assert char.get_attribute("wisdom", default=5) == 5
        # Pin the `default: int = 0` signature default (no explicit default passed).
        assert char.get_attribute("missing") == 0

    @allure.story("Character inventory")
    @allure.title("Character inventory supports adding and removing items")
    def test_inventory_add_and_remove(self):
        char = Character(name="Cassius")
        char.add_item_to_inventory(_DAGGER)
        assert _DAGGER in char.inventory
        char.remove_item_from_inventory(_DAGGER)
        assert _DAGGER not in char.inventory

    @allure.story("Character inventory")
    @allure.title("Removing an item not present in inventory raises ValueError naming the missing item")
    def test_remove_item_not_in_inventory_raises(self):
        char = Character(name="Cassius")
        with pytest.raises(ValueError, match=_DAGGER):
            char.remove_item_from_inventory("dagger")


@allure.epic("Memory & Persistence")
@allure.feature("Domain models")
class TestNPCCard:
    @allure.story("NPCCard fields")
    @allure.title("A new NPCCard starts with an empty conversation history list")
    def test_conversation_history_starts_empty(self, sample_npc):
        assert sample_npc.conversation_history == []

    @allure.story("NPCCard fields")
    @allure.title("A new NPCCard defaults to a 'neutral' current mood")
    def test_current_mood_default(self, sample_npc):
        assert sample_npc.current_mood == "neutral"

    @allure.story("Alias dedup")
    @allure.title("_dedup_preserving_order drops blanks and duplicates while keeping first-seen order")
    def test_dedup_preserving_order(self):
        # Pins both the `not stripped or stripped in seen` skip and the `seen.add(stripped)`
        # bookkeeping: a real duplicate and a blank must both be dropped, order preserved.
        assert _dedup_preserving_order(["Marcus", "Marcus"]) == ["Marcus"]
        assert _dedup_preserving_order(["", "Marcus"]) == ["Marcus"]
        assert _dedup_preserving_order(["Marcus", "the guard", "Marcus"]) == ["Marcus", "the guard"]


@allure.epic("Narrative Delivery")
@allure.feature("NPC label formatting")
class TestNPCCardLabelForPlayer:
    """``NPCCard.label_for_player`` gates name reveals on ``PlayerState.known_npcs``.

    Used by the Narrator (scene's ``npcs_present`` line) and the plan
    executor (``raw_outputs.new_npcs``). The three branches are
    exercised here against a minimal stand-in for ``GameState`` so the
    model test suite does not pull in full-game fixtures.
    """

    @allure.story("Known NPC")
    @allure.title("label_for_player returns 'Name (Occupation)' when the NPC's UUID is in player.known_npcs")
    def test_known_npc_renders_name_and_occupation(self):
        npc = NPCCard(
            name="Marcus",
            occupation="centurion",
            short_descriptor="a tall man in a red cloak",
        )
        gs = _fake_game_state({npc.uuid})

        assert npc.label_for_player(gs, role_fallback="soldier") == "Marcus (centurion)"

    @allure.story("Known NPC")
    @allure.title("label_for_player returns the bare name when an introduced NPC has no occupation")
    def test_known_npc_without_occupation_drops_empty_parentheses(self):
        npc = NPCCard(name="Marcus")
        gs = _fake_game_state({npc.uuid})

        assert npc.label_for_player(gs, role_fallback="soldier") == "Marcus"

    @allure.story("Unknown NPC")
    @allure.title("label_for_player returns the short_descriptor when the NPC is not yet introduced")
    def test_unknown_npc_with_descriptor_returns_descriptor(self):
        npc = NPCCard(
            name="Marcus",
            occupation="centurion",
            short_descriptor="a tall man in a red cloak",
        )
        gs = _fake_game_state()

        assert npc.label_for_player(gs, role_fallback="soldier") == "a tall man in a red cloak"

    @allure.story("Unknown NPC")
    @allure.title("label_for_player falls back to role when the card has no short_descriptor")
    def test_unknown_npc_without_descriptor_falls_back_to_role(self):
        npc = NPCCard(name="Marcus", occupation="centurion")
        gs = _fake_game_state()

        assert npc.label_for_player(gs, role_fallback="soldier") == "soldier"


@allure.epic("Memory & Persistence")
@allure.feature("Domain models")
class TestNPCCardPhysicalStatus:
    @allure.story("NPCCard physical status")
    @allure.title("A new NPCCard defaults to a 'healthy' physical status")
    def test_default_is_healthy(self, sample_npc):
        assert sample_npc.physical_status == "healthy"

    @allure.story("NPCCard physical status")
    @allure.title("NPCCard accepts a free-form multi-word physical status like 'wounded left arm'")
    def test_custom_value(self):
        npc = NPCCard(name="Brutus", occupation="senator", physical_status="wounded left arm")
        assert npc.physical_status == "wounded left arm"


@allure.epic("Memory & Persistence")
@allure.feature("Domain models")
class TestLocation:
    @allure.story("Location defaults")
    @allure.title("A new Location has its name set and empty npcs_present and points_of_interest lists")
    def test_defaults(self, sample_location):
        assert sample_location.name == "Forum Romanum"
        assert sample_location.npcs_present == []
        assert sample_location.points_of_interest == []

    @allure.story("Location NPC membership")
    @allure.title("Location.add_npc places the NPC UUID into the npcs_present list")
    def test_add_npc(self, sample_location):
        sample_location.add_npc(_NPC_A)
        assert _NPC_A in sample_location.npcs_present

    @allure.story("Location NPC membership")
    @allure.title("Adding the same NPC twice to a Location is idempotent and keeps a single entry")
    def test_add_npc_idempotent(self, sample_location):
        sample_location.add_npc(_NPC_A)
        sample_location.add_npc(_NPC_A)
        assert sample_location.npcs_present.count(_NPC_A) == 1

    @allure.story("Location NPC membership")
    @allure.title("Location.remove_npc drops the NPC UUID from the npcs_present list")
    def test_remove_npc(self, sample_location):
        sample_location.add_npc(_NPC_A)
        sample_location.remove_npc(_NPC_A)
        assert _NPC_A not in sample_location.npcs_present

    @allure.story("Location NPC membership")
    @allure.title("Removing an NPC not currently in the Location is a silent no-op")
    def test_remove_npc_not_present_is_noop(self, sample_location):
        sample_location.remove_npc("ghost")

    @allure.story("Location object state")
    @allure.title("record_object_state writes a normalized entry into object_states and returns True")
    def test_record_object_state_writes_normalized_key(self, sample_location):
        wrote = sample_location.record_object_state("Wooden_Shutter", "splintered")
        assert wrote is True
        assert sample_location.object_states == {"wooden shutter": "splintered"}

    @allure.story("Location object state")
    @allure.title("record_object_state collapses snake_case and mixed-case keys to the same slot")
    def test_record_object_state_collapses_paraphrases(self, sample_location):
        sample_location.record_object_state("wooden_shutter", "cracked")
        sample_location.record_object_state("Wooden Shutter", "splintered")
        assert sample_location.object_states == {"wooden shutter": "splintered"}

    @allure.story("Location object state")
    @allure.title("record_object_state returns False without writing when the key is empty or whitespace")
    def test_record_object_state_empty_key(self, sample_location):
        assert sample_location.record_object_state("", "splintered") is False
        assert sample_location.record_object_state("   ", "splintered") is False
        assert sample_location.object_states == {}

    @allure.story("Location object state")
    @allure.title("record_object_state returns False without writing when the state description is empty")
    def test_record_object_state_empty_description(self, sample_location):
        assert sample_location.record_object_state("shutter", "") is False
        assert sample_location.object_states == {}

    @allure.story("Location object state")
    @allure.title("A new Location starts with an empty object_states dict that is independent per instance")
    def test_object_states_default_per_instance(self):
        first = Location(name="A")
        second = Location(name="B")
        first.object_states["shutter"] = "splintered"
        assert second.object_states == {}

    @allure.story("Points of interest")
    @allure.title("POI name cleaning drops whitespace-only aliases instead of keeping a blank entry")
    def test_poi_names_drop_whitespace_only_alias(self):
        # Pins clean_names' `name and name.strip()` filter against the `or` mutant,
        # which would let a whitespace-only alias through as an empty string.
        loc = Location(name="Forum", points_of_interest=[{"names": ["   ", "Statue"]}])
        assert loc.points_of_interest[0].names == ["Statue"]


@allure.epic("Memory & Persistence")
@allure.feature("Domain models")
class TestSetting:
    @allure.story("Setting fields")
    @allure.title("A Setting stores its required name, time_period, and region fields")
    def test_required_fields(self, simple_setting):
        assert simple_setting.name == "Ancient Rome"
        assert simple_setting.time_period == "1st century AD"
        assert simple_setting.region == "Italy"

    @allure.story("Setting fields")
    @allure.title("A new Setting has empty key_persons, key_events, and locations lists by default")
    def test_optional_lists_default_empty(self):
        setting = Setting(name="X", time_period="Y", region="Z", summary="S")
        assert setting.key_persons == []
        assert setting.key_events == []
        assert setting.locations == []

    @allure.story("Setting fields")
    @allure.title("A new Setting has empty traditions and technologies metadata lists")
    def test_optional_metadata_defaults_empty(self):
        setting = Setting(name="X", time_period="Y", region="Z", summary="S")
        assert setting.traditions == []
        assert setting.technologies == []

    @allure.story("Setting fields")
    @allure.title("A Setting preserves key_persons entries as supplied dictionaries")
    def test_key_persons_stored(self, simple_setting):
        assert simple_setting.key_persons[0]["name"] == "Augustus"

    @allure.story("Setting fields")
    @allure.title("A Setting inherits a UUID from BaseModel")
    def test_has_uuid(self, simple_setting):
        assert isinstance(simple_setting.uuid, uuid_mod.UUID)


@allure.epic("Memory & Persistence")
@allure.feature("Relationship model")
class TestRelationshipKindCoercion:
    @allure.story("Kind coercion")
    @allure.title("A valid lowercase kind string is accepted and coerced to the enum member")
    def test_valid_kind_string_accepted(self):
        rel = Relationship(target_uuid="npc-1", kind="enemy")
        assert rel.kind == RelationshipKind.ENEMY

    @allure.story("Kind coercion")
    @allure.title("An uppercase kind string is normalised to the correct enum member")
    def test_kind_is_case_insensitive(self):
        rel = Relationship(target_uuid="npc-1", kind="ENEMY")
        assert rel.kind == RelationshipKind.ENEMY

    @allure.story("Kind coercion")
    @allure.title("Leading and trailing whitespace is stripped before enum coercion")
    def test_kind_strips_whitespace(self):
        rel = Relationship(target_uuid="npc-1", kind="  ally  ")
        assert rel.kind == RelationshipKind.ALLY

    @allure.story("Kind coercion")
    @allure.title("An unrecognised kind string (e.g. an LLM typo) falls back to NEUTRAL with no error")
    def test_unknown_kind_falls_back_to_neutral(self):
        rel = Relationship(target_uuid="npc-1", kind="muderous")
        assert rel.kind == RelationshipKind.NEUTRAL

    @allure.story("Kind coercion")
    @allure.title("Every valid RelationshipKind value is accepted as a kind string")
    def test_all_valid_kinds_accepted(self):
        for kind in RelationshipKind:
            rel = Relationship(target_uuid="npc-1", kind=kind)
            assert rel.kind == kind


@allure.epic("Memory & Persistence")
@allure.feature("Relationship model")
class TestRelationshipIntensity:
    @allure.story("Intensity bounds")
    @allure.title("Default intensity is 0 when not specified")
    def test_default_intensity_is_zero(self):
        rel = Relationship(target_uuid="npc-1", kind=RelationshipKind.NEUTRAL)
        assert rel.intensity == 0

    @allure.story("Intensity bounds")
    @allure.title("Minimum intensity of -3 is accepted")
    def test_min_intensity_accepted(self):
        rel = Relationship(target_uuid="npc-1", kind=RelationshipKind.ENEMY, intensity=-3)
        assert rel.intensity == -3

    @allure.story("Intensity bounds")
    @allure.title("Maximum intensity of +3 is accepted")
    def test_max_intensity_accepted(self):
        rel = Relationship(target_uuid="npc-1", kind=RelationshipKind.ALLY, intensity=3)
        assert rel.intensity == 3

    @allure.story("Intensity bounds")
    @allure.title("Intensity below -3 raises a ValidationError")
    def test_intensity_below_min_raises(self):
        with pytest.raises(ValidationError):
            Relationship(target_uuid="npc-1", kind=RelationshipKind.ENEMY, intensity=-4)

    @allure.story("Intensity bounds")
    @allure.title("Intensity above +3 raises a ValidationError")
    def test_intensity_above_max_raises(self):
        with pytest.raises(ValidationError):
            Relationship(target_uuid="npc-1", kind=RelationshipKind.ALLY, intensity=4)


@allure.epic("Memory & Persistence")
@allure.feature("Relationship model")
class TestRelationshipValidation:
    @allure.story("Schema validation")
    @allure.title("Omitting target_uuid raises a ValidationError")
    def test_missing_target_uuid_raises(self):
        with pytest.raises(ValidationError):
            Relationship(kind=RelationshipKind.ENEMY)  # type: ignore[call-arg]

    @allure.story("Schema validation")
    @allure.title("Omitting kind raises a ValidationError")
    def test_missing_kind_raises(self):
        with pytest.raises(ValidationError):
            Relationship(target_uuid="npc-1")  # type: ignore[call-arg]

    @allure.story("Schema validation")
    @allure.title("Optional fields default to empty string and None when not provided")
    def test_optional_fields_default_correctly(self):
        rel = Relationship(target_uuid="npc-1", kind=RelationshipKind.FRIEND)
        assert rel.note == ""
        assert rel.established_turn is None
        assert rel.source_thread_uuid is None

    @allure.story("Round-trip")
    @allure.title("Relationship round-trips through model_dump(mode=json) without losing any field")
    def test_round_trip_via_model_dump(self):
        rel = Relationship(
            target_uuid="npc-42",
            kind=RelationshipKind.ENEMY,
            intensity=-2,
            note="old grudge",
            established_turn=5,
        )
        dumped = rel.model_dump(mode="json")
        restored = Relationship.model_validate(dumped)
        assert restored.target_uuid == rel.target_uuid
        assert restored.kind == rel.kind
        assert restored.intensity == rel.intensity
        assert restored.note == rel.note
        assert restored.established_turn == rel.established_turn


_GUARD = "guard"


_MORNING_CLOCK = 8.0


_AFTERNOON_HOURS = 13


_EVENING_HOURS = 19


_PAST_MIDNIGHT_HOURS = 25


_ACCUMULATED_CLOCK = 12.0


_HALF_DAY_HOURS = 6


_NIGHT_HOURS = 3


_DAWN_BOUNDARY = 6.0


_NOON_BOUNDARY = 12.0


_EVENING_BOUNDARY = 18.0


_FULL_DAY_HOURS = 24.0


@allure.epic("Memory & Persistence")
@allure.feature("GameState model")
class TestGameStateFields:
    """Tests for GameState fields and initial values."""

    @allure.story("Model fields")
    @allure.title("GameState declares fields for turn_count, game_clock, and conversation_log")
    def test_has_own_fields(self):
        field_names = set(GameState.model_fields)
        assert "turn_count" in field_names
        assert "game_clock" in field_names
        assert "conversation_log" in field_names

    @allure.story("Initial values")
    @allure.title("A new GameState begins at turn 0, scene 0, clock 0.0, 'morning' time, with no NPCs")
    def test_initial_values(self, game_state):
        assert game_state.turn_count == 0
        assert game_state.scene_number == 0
        assert game_state.game_clock == float(0)
        assert game_state.game_time == "morning"
        assert game_state.npcs == {}

    @allure.story("Initial values")
    @allure.title("A new GameState starts with empty locations dict and empty scene_conversation_log")
    def test_initial_collections(self, game_state):
        assert game_state.locations == {}
        assert game_state.scene_conversation_log == []


@allure.epic("Memory & Persistence")
@allure.feature("GameState model")
class TestGameStateClockAdvance:
    """Tests for GameState.advance_clock time-of-day transitions."""

    @allure.story("Clock advance")
    @allure.title("Advancing the clock to 8.0 hours places the game in the 'morning' time-of-day bucket")
    def test_advance_clock_morning(self, game_state):
        game_state.advance_clock(_MORNING_CLOCK)
        assert game_state.game_clock == _MORNING_CLOCK
        assert game_state.game_time == "morning"

    @allure.story("Clock advance")
    @allure.title("Advancing the clock past 13 hours places the game in the 'afternoon' time-of-day bucket")
    def test_advance_clock_afternoon(self, game_state):
        game_state.advance_clock(_AFTERNOON_HOURS)
        assert game_state.game_time == "afternoon"

    @allure.story("Clock advance")
    @allure.title("Advancing the clock past 19 hours places the game in the 'evening' time-of-day bucket")
    def test_advance_clock_evening(self, game_state):
        game_state.advance_clock(_EVENING_HOURS)
        assert game_state.game_time == "evening"

    @allure.story("Clock advance")
    @allure.title("Advancing the clock by 3 hours from the start places the game into 'night'")
    def test_advance_clock_night(self, game_state):
        game_state.advance_clock(_NIGHT_HOURS)
        assert game_state.game_time == "night"

    @allure.story("Clock advance")
    @allure.title("Advancing the clock beyond 24 hours wraps around midnight and resolves to 'night'")
    def test_advance_clock_wraps_around_midnight(self, game_state):
        game_state.advance_clock(_PAST_MIDNIGHT_HOURS)
        assert game_state.game_time == "night"

    @allure.story("Clock advance")
    @allure.title("Successive calls to advance_clock sum the hours rather than replacing them")
    def test_advance_clock_accumulates(self, game_state):
        game_state.advance_clock(_HALF_DAY_HOURS)
        game_state.advance_clock(_HALF_DAY_HOURS)
        assert game_state.game_clock == _ACCUMULATED_CLOCK

    @allure.story("Clock advance")
    @allure.title("Time-of-day boundaries are exclusive lower edges: 6h is morning, 12h afternoon, 18h evening")
    def test_time_of_day_boundaries_are_exclusive(self, game_state):
        # Each boundary pins a `<` against its `<=` mutant: at exactly the edge
        # the later bucket must win (6→morning not night, 12→afternoon, 18→evening).
        game_state.advance_clock(_DAWN_BOUNDARY)
        assert game_state.game_time == "morning"
        game_state.advance_clock(_NOON_BOUNDARY - _DAWN_BOUNDARY)
        assert game_state.game_time == "afternoon"
        game_state.advance_clock(_EVENING_BOUNDARY - _NOON_BOUNDARY)
        assert game_state.game_time == "evening"

    @allure.story("Clock advance")
    @allure.title("A clock of exactly 24h wraps to 0 (midnight → night), confirming the modulo-24 reduction")
    def test_clock_wraps_at_exactly_24_hours(self, game_state):
        # Pins `new_clock % 24`: 24 % 24 == 0 → night, whereas 24 % 25 == 24 → evening.
        game_state.advance_clock(_FULL_DAY_HOURS)
        assert game_state.game_clock == _FULL_DAY_HOURS
        assert game_state.game_time == "night"


@allure.epic("Memory & Persistence")
@allure.feature("GameState model")
class TestPlayerState:
    @allure.story("PlayerState")
    @allure.title("PlayerState declares fields for name, location_id, and inventory")
    def test_has_own_fields(self):
        field_names = set(PlayerState.model_fields)
        assert "name" in field_names
        assert "location_id" in field_names
        assert "inventory" in field_names

    @allure.story("PlayerState")
    @allure.title("A new PlayerState defaults to name 'Player', empty inventory, and no location")
    def test_defaults(self):
        ps = PlayerState()
        assert ps.name == "Player"
        assert ps.inventory == []
        assert ps.location_id is None
        assert ps.known_npcs == set()
        assert ps.player_event_log == []
        assert ps.learned_facts == set()

    @allure.story("PlayerState")
    @allure.title("PlayerState accepts a custom player name at construction time")
    def test_custom_name(self):
        ps = PlayerState(name="Maximus")
        assert ps.name == "Maximus"


@allure.epic("Memory & Persistence")
@allure.feature("GameState model")
class TestSceneNPCInit:
    """Tests for SceneNPC initialization."""

    @allure.story("SceneNPC init")
    @allure.title("A SceneNPC constructed with only a role has no UUID yet")
    def test_uuid_none_by_default(self):
        snpc = SceneNPC(role=_GUARD)
        assert snpc.uuid is None

    @allure.story("SceneNPC init")
    @allure.title("Constructing a SceneNPC with an explicit UUID stores it on the model")
    def test_uuid_arg_stored(self):
        snpc = SceneNPC(role="merchant", uuid=make_uuid("abc-123"))
        assert snpc.uuid == make_uuid("abc-123")

    @allure.story("SceneNPC init")
    @allure.title("SceneNPC repr exposes role and uuid=None before init and the UUID afterwards")
    def test_repr(self):
        snpc = SceneNPC(role=_GUARD)
        assert _GUARD in repr(snpc)
        assert "None" in repr(snpc)
        snpc.uuid = make_uuid("abc")
        assert str(make_uuid("abc")) in repr(snpc)


@allure.epic("Memory & Persistence")
@allure.feature("GameState model")
class TestSceneNPCSerialization:
    """Tests for SceneNPC pydantic serialization round-tripping."""

    @allure.story("SceneNPC serialization")
    @allure.title("SceneNPC.model_dump serializes role and UUID into a plain dict")
    def test_model_dump(self):
        snpc = SceneNPC(role="beggar", uuid=make_uuid("uuid-42"))
        assert snpc.model_dump() == {"role": "beggar", "uuid": make_uuid("uuid-42")}

    @allure.story("SceneNPC serialization")
    @allure.title("An uninitialized SceneNPC serializes with uuid=None")
    def test_model_dump_uninitialised(self):
        snpc = SceneNPC(role=_GUARD)
        assert snpc.model_dump() == {"role": "guard", "uuid": None}

    @allure.story("SceneNPC serialization")
    @allure.title("SceneNPC model_dump/model_validate round-trips role and UUID")
    def test_model_validate_roundtrip(self):
        original = SceneNPC(role="scribe", uuid=make_uuid("uuid-99"))
        restored = SceneNPC.model_validate(original.model_dump())
        assert restored.role == "scribe"
        assert restored.uuid == make_uuid("uuid-99")

    @allure.story("SceneNPC serialization")
    @allure.title("SceneNPC.model_validate without a UUID produces a fresh uninitialized SceneNPC")
    def test_model_validate_without_uuid(self):
        restored = SceneNPC.model_validate({"role": "merchant"})
        assert restored.role == "merchant"
        assert restored.uuid is None


@allure.epic("Player Interfaces")
@allure.feature("Character creation")
@allure.story("Template character")
@allure.title("TEMPLATE_CHARACTER is a valid PlayerCharacterInput instance")
def test_template_is_player_character_input() -> None:
    assert isinstance(TEMPLATE_CHARACTER, PlayerCharacterInput)


@allure.epic("Player Interfaces")
@allure.feature("Character creation")
@allure.story("Template character")
@allure.title("TEMPLATE_CHARACTER carries a non-empty appearance and inventory")
def test_template_has_visual_attributes_and_inventory() -> None:
    assert TEMPLATE_CHARACTER.appearance.strip()
    assert TEMPLATE_CHARACTER.inventory
    # No empty items leaked in.
    assert all(item.strip() for item in TEMPLATE_CHARACTER.inventory)


def _make_game_state(**kwargs) -> GameState:
    kg = KnowledgeGraph()
    return GameState(
        setting=Setting(name="Rome", time_period="1 AD", region="Italy", summary=""),
        knowledge_graph=kg,
        **kwargs,
    )


@allure.epic("Game Timeline")
@allure.feature("Turn & round tracking")
class TestPlayerStatePhysicalStatus:
    @allure.story("Player physical status")
    @allure.title("A freshly constructed PlayerState defaults to 'healthy' physical status")
    def test_default_is_healthy(self):
        ps = PlayerState()
        assert ps.physical_status == "healthy"

    @allure.story("Player physical status")
    @allure.title("PlayerState accepts a custom physical_status argument at construction time")
    def test_can_set_status(self):
        ps = PlayerState(physical_status="stunned")
        assert ps.physical_status == "stunned"

    @allure.story("Player physical status")
    @allure.title("GameState exposes the player's physical status through the player attribute")
    def test_game_state_player_has_status(self):
        gs = _make_game_state()
        assert gs.player.physical_status == "healthy"


@allure.epic("Game Timeline")
@allure.feature("Turn & round tracking")
class TestGameStateRoundNumber:
    @allure.story("Round number")
    @allure.title("A freshly constructed GameState starts with round_number equal to zero")
    def test_default_round_number_is_zero(self):
        gs = _make_game_state()
        assert gs.round_number == 0

    @allure.story("Round number")
    @allure.title("GameState accepts a non-zero round_number at construction time")
    def test_can_set_round_number(self):
        gs = _make_game_state(round_number=5)
        assert gs.round_number == 5
