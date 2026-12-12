"""Tests for the ``GameRepository`` facade against a real Postgres."""

from __future__ import annotations

import uuid as _uuid

import allure
import pytest
import sqlalchemy

from db import tables as tbl
from tests.db.conftest import GameRepository

pytestmark = pytest.mark.db


@allure.epic("Memory & Persistence")
@allure.feature("Game repository")
class TestUpdateSession:
    @allure.story("Session update")
    @allure.title("update_session(state=...) writes state and leaves language untouched")
    @pytest.mark.asyncio
    async def test_update_state_only(self, repo: GameRepository, async_session) -> None:
        row = await repo.sessions.create_web("11111111-1111-1111-1111-111111111111")
        session_id = row["id"]

        await repo.sessions.update(session_id, state="playing")

        refreshed = await async_session.execute(
            sqlalchemy.select(tbl.sessions).where(tbl.sessions.c.id == session_id),
        )
        after = refreshed.mappings().one()
        assert after["state"] == "playing"
        assert after["language"] == row["language"]

    @allure.story("Session update")
    @allure.title("update_session(language=...) writes language and leaves state untouched")
    @pytest.mark.asyncio
    async def test_update_language_only(self, repo: GameRepository, async_session) -> None:
        row = await repo.sessions.create_web("22222222-2222-2222-2222-222222222222")
        session_id = row["id"]

        await repo.sessions.update(session_id, language="Russian")

        refreshed = await async_session.execute(
            sqlalchemy.select(tbl.sessions).where(tbl.sessions.c.id == session_id),
        )
        after = refreshed.mappings().one()
        assert after["language"] == "Russian"
        assert after["state"] == row["state"]

    @allure.story("Session update")
    @allure.title("update_session without kwargs is a no-op and leaves the row unchanged")
    @pytest.mark.asyncio
    async def test_noop_when_no_kwargs(self, repo: GameRepository, async_session) -> None:
        row = await repo.sessions.create_web("33333333-3333-3333-3333-333333333333")
        session_id = row["id"]

        await repo.sessions.update(session_id)

        refreshed = await async_session.execute(
            sqlalchemy.select(tbl.sessions).where(tbl.sessions.c.id == session_id),
        )
        after = refreshed.mappings().one()
        assert after["state"] == row["state"]
        assert after["language"] == row["language"]


@allure.epic("Memory & Persistence")
@allure.feature("Game repository")
class TestRollback:
    @allure.story("Transaction control")
    @allure.title("rollback discards uncommitted inserts within the active savepoint")
    @pytest.mark.asyncio
    async def test_rollback_discards_insert(self, repo: GameRepository, async_session) -> None:
        player_id = "44444444-4444-4444-4444-444444444444"
        await repo.sessions.create_web(player_id)

        await repo.rollback()

        query_result = await async_session.execute(
            sqlalchemy.select(tbl.sessions).where(tbl.sessions.c.web_player_id == player_id),
        )
        assert query_result.mappings().first() is None


@allure.epic("Memory & Persistence")
@allure.feature("Accounts")
@allure.story("Mature content")
@allure.title("New accounts start with mature content off; set_mature_content flips it both ways")
@pytest.mark.asyncio
async def test_set_mature_content_round_trip(repo: GameRepository) -> None:
    account = await repo.accounts.get_or_create_for_invited_user("supabase-user-1", "adult@example.com")
    assert account["mature_content"] is False

    await repo.accounts.set_mature_content(str(account["id"]), True)
    stored = await repo.accounts.get_by_supabase_user_id("supabase-user-1")
    assert stored is not None
    assert stored["mature_content"] is True

    await repo.accounts.set_mature_content(str(account["id"]), False)
    stored = await repo.accounts.get_by_supabase_user_id("supabase-user-1")
    assert stored is not None
    assert stored["mature_content"] is False


def _player_id() -> str:
    return str(_uuid.uuid4())


@allure.epic("Memory & Persistence")
@allure.feature("Game repository")
class TestWebSessionLifecycle:
    @allure.story("Web session bootstrap")
    @allure.title("create_web_session inserts a new row for an unknown web_player_id")
    @pytest.mark.asyncio
    async def test_create_inserts_new_row(self, repo: GameRepository) -> None:
        player_id = _player_id()
        row = await repo.sessions.create_web(player_id)

        assert str(row["web_player_id"]) == player_id
        assert row["state"] == "idle"
        assert row["language"] == "English"
        assert row["id"]

    @allure.story("Web session bootstrap")
    @allure.title("get_latest_web_session returns None when the player has no session yet")
    @pytest.mark.asyncio
    async def test_get_latest_none_for_unknown_player(self, repo: GameRepository) -> None:
        assert await repo.sessions.get_latest_web(_player_id()) is None

    @allure.story("Web session bootstrap")
    @allure.title("create_web_session called twice for one player produces two distinct session rows")
    @pytest.mark.asyncio
    async def test_two_games_produce_two_sessions(self, repo: GameRepository) -> None:
        player_id = _player_id()
        first = await repo.sessions.create_web(player_id)
        second = await repo.sessions.create_web(player_id)

        assert first["id"] != second["id"]
        assert str(first["web_player_id"]) == str(second["web_player_id"]) == player_id

    @allure.story("Web session bootstrap")
    @allure.title("get_latest_web_session returns the most recently created row for the player")
    @pytest.mark.asyncio
    async def test_get_latest_returns_newest(self, repo: GameRepository) -> None:
        player_id = _player_id()
        await repo.sessions.create_web(player_id)
        newest = await repo.sessions.create_web(player_id)

        latest = await repo.sessions.get_latest_web(player_id)
        assert latest is not None
        assert latest["id"] == newest["id"]

    @allure.story("Web session bootstrap")
    @allure.title("archive hides a failed-start session so the player's previous game stays current")
    @pytest.mark.asyncio
    async def test_archive_hides_failed_start(self, repo: GameRepository) -> None:
        player_id = _player_id()
        previous = await repo.sessions.create_web(player_id)
        failed = await repo.sessions.create_web(player_id)

        await repo.sessions.archive(failed["id"])

        latest = await repo.sessions.get_latest_web(player_id)
        assert latest is not None
        assert latest["id"] == previous["id"]
