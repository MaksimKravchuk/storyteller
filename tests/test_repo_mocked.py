"""Mocked-``AsyncSession`` unit tests for the ``db.repo_*`` stores.

The DB-backed tests under ``tests/db/`` carry ``pytest.mark.db`` and only run
under the ``test-db`` job. These mocked variants exercise the Python-side code
paths (validation, payload construction, result mapping) under the plain
``test`` job, so they run anywhere — no Postgres / testcontainers needed.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import allure
import pytest
from sqlalchemy.dialects import postgresql

from db.repo_admin import fetch_session_models
from db.repo_ai_logs import AILogStore, _usage_by_model_stmt
from db.repo_saver import StateSaver
from db.repo_settings import AdminSettingsStore
from knowledge.graph import KnowledgeGraph
from models.game_state import GameState
from models.setting import Setting

_OVERLONG_MODEL_ID = "x" * 201

_INVALID_PAYLOADS = (
    ("unknown role", ("mastermind", "openai", "gpt-5.4"), "unknown role"),
    ("unknown provider", ("narrator", "cohere", "command-r"), "unknown provider"),
    ("empty model_id", ("narrator", "openai", ""), "model_id"),
    ("overlong model_id", ("narrator", "openai", _OVERLONG_MODEL_ID), "model_id"),
)


def _session_with_rows(rows: list[dict]) -> AsyncMock:
    """Build an AsyncSession mock whose ``execute()`` returns the given result mappings."""
    session = AsyncMock()
    mapping_result = MagicMock()
    mapping_result.all.return_value = rows
    query_result = MagicMock()
    query_result.mappings.return_value = mapping_result
    session.execute.return_value = query_result
    return session


@allure.epic("Admin panel")
@allure.feature("Session models")
@allure.story("fetch_session_models")
@pytest.mark.asyncio
class TestFetchSessionModels:
    """``db.repo_admin.fetch_session_models`` maps (agent, model, calls) rows."""

    @allure.title("fetch_session_models returns each (agent, model) row with its call count")
    async def test_fetch_session_models_maps_rows(self) -> None:
        rows = [
            {"agent_name": "director", "model": "gpt-5.4-mini", "calls": 42},
            {"agent_name": "narrator", "model": "claude-opus-4-6", "calls": 3},
        ]
        session = _session_with_rows(rows)

        assert await fetch_session_models(session, "sess-xyz") == rows
        session.execute.assert_awaited_once()

    @allure.title("fetch_session_models returns an empty list when the session has no AI calls")
    async def test_fetch_session_models_empty(self) -> None:
        assert await fetch_session_models(_session_with_rows([]), "sess-empty") == []


@allure.epic("Memory & Persistence")
@allure.feature("State saver")
@allure.story("Replace game")
@pytest.mark.asyncio
class TestStateSaverUuid:
    """Guards the ``snapshot_from_engine`` / ``restore_engine`` id mismatch.

    It surfaced when a player started a second game on the same web session:
    the upsert on ``session_id`` keeps the existing row's ``id``, so the
    newly-generated ``game_state.uuid`` used to end up returned in the snapshot
    while the DB carried the old id, causing the next
    ``/api/games/{id}/actions`` call to fail the ownership check with
    "Game not found".
    """

    @allure.title("save() aligns game_state.uuid with the id the DB kept on ON CONFLICT (session_id)")
    async def test_save_aligns_uuid_with_db_returned_id(self) -> None:
        existing_id = "00000000-0000-0000-0000-000000000001"
        session = AsyncMock()
        upsert_result = MagicMock()
        upsert_result.scalar_one.return_value = existing_id
        session.execute.return_value = upsert_result

        setting = Setting(name="Rome", time_period="1 AD", region="Italy", summary="Eternal city")
        game_state = GameState(setting=setting, knowledge_graph=KnowledgeGraph())
        assert game_state.uuid != existing_id  # new engine uuid, never seen by DB

        saver = StateSaver(session)
        await saver.save("session-xyz", game_state, game_state.knowledge_graph, [])

        assert game_state.uuid == existing_id


@allure.epic("Admin panel")
@allure.feature("Model overrides")
@pytest.mark.asyncio
class TestAdminSettingsStore:
    """``db.repo_settings.AdminSettingsStore`` — complements ``tests/db/test_repo_settings.py``."""

    @allure.story("get_model_overrides")
    @allure.title("get_model_overrides returns empty dict when no rows are stored")
    async def test_empty_returns_empty_dict(self) -> None:
        store = AdminSettingsStore(_session_with_rows([]))
        assert await store.get_model_overrides() == {}

    @allure.story("get_model_overrides")
    @allure.title("get_model_overrides strips the 'model.' prefix from the key and maps rows to tuples")
    async def test_rows_are_mapped_to_role_tuples(self) -> None:
        store = AdminSettingsStore(
            _session_with_rows(
                [
                    {"key": "model.narrator", "provider": "anthropic", "model_id": "claude-opus-4-6"},
                    {"key": "model.director", "provider": "openai", "model_id": "gpt-5.4-mini"},
                ]
            )
        )
        result = await store.get_model_overrides()
        assert result == {
            "narrator": ("anthropic", "claude-opus-4-6"),
            "director": ("openai", "gpt-5.4-mini"),
        }

    @allure.story("set_model")
    @allure.title("set_model runs an UPSERT-shaped statement through the session")
    async def test_set_model_issues_statement(self) -> None:
        session = AsyncMock()
        store = AdminSettingsStore(session)

        await store.set_model("director", "openai", "gpt-5.4-mini")

        session.execute.assert_awaited_once()
        stmt = session.execute.await_args.args[0]
        assert stmt.table.name == "admin_settings"

    @allure.story("set_model")
    @allure.title("set_model rejects invalid inputs with ValueError before touching the session")
    @pytest.mark.parametrize(
        ("role", "provider", "model_id", "expected_match"),
        [(args[0], args[1], args[2], err) for _label, args, err in _INVALID_PAYLOADS],
        ids=[label for label, _args, _err in _INVALID_PAYLOADS],
    )
    async def test_set_model_rejects_invalid_input(
        self,
        role: str,
        provider: str,
        model_id: str,
        expected_match: str,
    ) -> None:
        session = AsyncMock()
        store = AdminSettingsStore(session)
        with pytest.raises(ValueError, match=expected_match):
            await store.set_model(role, provider, model_id)
        session.execute.assert_not_awaited()


@allure.epic("Persistence")
@allure.feature("AI call logs")
@allure.story("Budget usage")
class TestUsageByModel:
    """Budget guard reads one aggregate row per model, not the per-session/day breakdown."""

    @allure.title("usage_by_model statement groups by model only and sums tokens in SQL")
    def test_usage_by_model_stmt_groups_by_model_only(self) -> None:
        sql = str(_usage_by_model_stmt().compile(dialect=postgresql.dialect())).lower()

        group_by = sql.split("group by", 1)[1]
        assert group_by.strip() == "ai_call_logs.model"
        assert "sum(ai_call_logs.prompt_tokens)" in sql

    @allure.title("usage_by_model returns plain dict rows")
    @pytest.mark.asyncio
    async def test_usage_by_model_returns_dicts(self) -> None:
        session = MagicMock()
        result = MagicMock()
        result.mappings.return_value = [{"model": "gpt-x", "prompt_tokens": 3}]
        session.execute = AsyncMock(return_value=result)

        assert await AILogStore(session).usage_by_model() == [{"model": "gpt-x", "prompt_tokens": 3}]
