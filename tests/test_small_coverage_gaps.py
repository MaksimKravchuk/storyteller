"""Focused tests to cover small remaining gaps across config, prompts, filters, helpers."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

import allure
import pytest
from fastapi.encoders import jsonable_encoder

from cast.scene_place import UNKNOWN_SCENE_LOCATION, place_key, resolve_scene_location_id
from config import Config, get_api_key_for_provider, load_config
from knowledge import node as node_mod, query as query_mod
from prompts.base_template import PromptSection, PromptTemplate
from tests._uuid_helpers import make_uuid
from timeline.effect_memory import coerce_uuid

KnowledgeNode = node_mod.KnowledgeNode
KnowledgeScope = node_mod.KnowledgeScope
passes_location = query_mod.passes_location


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Defaults & model config")
class TestLoadConfig:
    @allure.story("Environment loading")
    @allure.title("load_config reads OPENAI_API_KEY and model overrides from the environment")
    def test_reads_env_vars(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "anthro-test")
        monkeypatch.setenv("DIRECTOR_MODEL", "gpt-custom")
        monkeypatch.setenv("AGENT_MODEL", "gpt-mini")
        monkeypatch.setenv("NARRATOR_MODEL", "gpt-narr")

        cfg = load_config()

        assert cfg.openai_api_key == "sk-test"
        assert cfg.anthropic_api_key == "anthro-test"
        assert cfg.director_model == "gpt-custom"
        assert cfg.agent_model == "gpt-mini"
        assert cfg.narrator_model == "gpt-narr"


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Defaults & model config")
class TestApiKeyForProvider:
    @allure.story("API key routing")
    @allure.title("get_api_key_for_provider returns the openai key for the openai provider")
    def test_openai(self):
        cfg = Config(openai_api_key="sk-o", anthropic_api_key="sk-a")
        assert get_api_key_for_provider("openai", cfg) == "sk-o"

    @allure.story("API key routing")
    @allure.title("get_api_key_for_provider returns the anthropic key for the anthropic provider")
    def test_anthropic(self):
        cfg = Config(openai_api_key="sk-o", anthropic_api_key="sk-a")
        assert get_api_key_for_provider("anthropic", cfg) == "sk-a"

    @allure.story("API key routing")
    @allure.title("get_api_key_for_provider returns None for any unknown provider")
    def test_unknown_returns_none(self):
        cfg = Config(openai_api_key="sk-o")
        assert get_api_key_for_provider("local", cfg) is None


@allure.epic("Scene & Exploration")
@allure.feature("Knowledge graph")
class TestPassesLocation:
    @allure.story("Query filtering")
    @allure.title("passes_location rejects a LOCAL node whose location_id does not match the query")
    def test_local_node_rejected_when_location_mismatches(self):
        node = KnowledgeNode(
            text="A local gossip",
            scope=KnowledgeScope.LOCAL,
            location_id=make_uuid("tavern"),
        )
        assert passes_location(node, make_uuid("market")) is False

    @allure.story("Query filtering")
    @allure.title("passes_location accepts a LOCAL node whose location_id matches the query")
    def test_local_node_accepted_when_location_matches(self):
        node = KnowledgeNode(
            text="A local gossip",
            scope=KnowledgeScope.LOCAL,
            location_id=make_uuid("tavern"),
        )
        assert passes_location(node, make_uuid("tavern")) is True


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Prompt templating")
class TestPromptTemplateBuilder:
    @allure.story("Section building")
    @allure.title("PromptSection.render raises ValueError when required vars are missing")
    def test_section_missing_required_var_raises(self):
        section = PromptSection(name="S", template="{name}", required_vars=["name"])

        with pytest.raises(ValueError, match="Missing template variables"):
            section.render()

    @allure.story("Section building")
    @allure.title("PromptTemplate renders all sections whose required vars are satisfied")
    def test_template_renders_satisfied_sections(self):
        section = PromptSection(name="greeting", template="Hello, {name}!", required_vars=["name"])
        template = PromptTemplate([section])

        assert template.render(name="world") == "Hello, world!"


@allure.epic("Player Interfaces")
@allure.feature("Admin dashboard")
class TestAdminJsonSerial:
    @allure.story("JSON serialisation")
    @allure.title("jsonable_encoder converts datetime objects to ISO-8601 strings")
    def test_datetime_serialises_to_isoformat(self):
        moment = datetime(2026, 4, 11, 12, 30, 0)
        assert jsonable_encoder({"when": moment}) == {"when": moment.isoformat()}

    @allure.story("JSON serialisation")
    @allure.title("jsonable_encoder converts uuid.UUID to its canonical string form")
    def test_uuid_serialises_to_str(self):
        sample = UUID("fb8f781a-af70-43be-bcca-7c94830a1ca2")
        assert jsonable_encoder({"id": sample}) == {"id": str(sample)}

    @allure.story("JSON serialisation")
    @allure.title("jsonable_encoder handles rows that mix UUIDs and datetimes (regression for /api/sessions 500)")
    def test_encoder_handles_uuid_in_row(self):
        row = {"id": uuid4(), "created_at": datetime(2026, 4, 11, 12, 30, 0)}
        payload = jsonable_encoder({"sessions": [row]})

        assert payload["sessions"][0]["id"] == str(row["id"])
        assert payload["sessions"][0]["created_at"] == row["created_at"].isoformat()


_SAMPLE_UUID = make_uuid("uuid-coerce-helpers-sample")


@allure.epic("Scene & Exploration")
@allure.feature("Scene Builder")
@allure.story("Resolve scene location_id")
class TestResolveSceneLocationId:
    """``resolve_scene_location_id`` maps a known place id to its UUID, anything else to the sentinel."""

    @allure.title("A place's short key resolves to that place")
    def test_short_key_resolves_known_place(self) -> None:
        other = make_uuid("uuid-coerce-helpers-other")
        assert resolve_scene_location_id(place_key(_SAMPLE_UUID), [other, _SAMPLE_UUID]) == _SAMPLE_UUID

    @allure.title("The short key matches case-insensitively and ignores surrounding whitespace")
    def test_short_key_is_case_insensitive(self) -> None:
        raw = "  {0}  ".format(place_key(_SAMPLE_UUID).upper())
        assert resolve_scene_location_id(raw, [_SAMPLE_UUID]) == _SAMPLE_UUID

    @allure.title("A full UUID string of a known place resolves to that place")
    def test_full_uuid_string_resolves_known_place(self) -> None:
        assert resolve_scene_location_id(str(_SAMPLE_UUID), [_SAMPLE_UUID]) == _SAMPLE_UUID

    @allure.title("A new snake_case key resolves to the sentinel")
    def test_new_key_yields_sentinel(self) -> None:
        assert resolve_scene_location_id("upper_village_path", [_SAMPLE_UUID]) == UNKNOWN_SCENE_LOCATION

    @allure.title("A UUID that is not a known place resolves to the sentinel")
    def test_unknown_uuid_yields_sentinel(self) -> None:
        assert resolve_scene_location_id(str(_SAMPLE_UUID), []) == UNKNOWN_SCENE_LOCATION

    @allure.title("Empty and None input resolve to the sentinel")
    @pytest.mark.parametrize("raw", ["", "   ", None])
    def test_empty_yields_sentinel(self, raw: str | None) -> None:
        assert resolve_scene_location_id(raw, [_SAMPLE_UUID]) == UNKNOWN_SCENE_LOCATION

    @allure.title("place_key is the first eight hex digits of the UUID")
    def test_place_key_shape(self) -> None:
        assert place_key(_SAMPLE_UUID) == _SAMPLE_UUID.hex[:8]


@allure.epic("Game Timeline")
@allure.feature("Effect applier")
@allure.story("Coerce effect_data uuid")
class TestCoerceUuid:
    """``coerce_uuid`` narrows JSON-roundtripped values into ``uuid.UUID``."""

    @allure.title("Passes a real UUID through unchanged")
    def test_passthrough_for_real_uuid(self) -> None:
        assert coerce_uuid(_SAMPLE_UUID) is _SAMPLE_UUID

    @allure.title("Parses a canonical UUID string into a UUID")
    def test_parses_uuid_string(self) -> None:
        assert coerce_uuid(str(_SAMPLE_UUID)) == _SAMPLE_UUID

    @allure.title("None input returns None (field omitted)")
    def test_none_returns_none(self) -> None:
        assert coerce_uuid(None) is None

    @allure.title("Empty string returns None (field omitted)")
    def test_empty_string_returns_none(self) -> None:
        assert coerce_uuid("") is None

    @allure.title("Garbage non-empty input raises ValueError (corruption is loud)")
    def test_garbage_string_raises(self) -> None:
        with pytest.raises(ValueError):
            coerce_uuid("not-a-uuid")
