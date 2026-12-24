"""Tests for accounts and personal login keys in Postgres, and the migration that introduced them."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import allure
import pytest
from sqlalchemy import text

from tests.db.conftest import create_account

pytestmark = [
    pytest.mark.db,
    allure.epic("Memory & Persistence"),
    allure.feature("Login links"),
    allure.story("Accounts"),
    pytest.mark.asyncio,
]


@allure.title("A login key opens its account until it is replaced or revoked, and is never stored in the clear")
async def test_login_key_lifecycle(repo) -> None:
    account_id = await repo.accounts.get_or_create(" Friend@Example.COM ")
    first = await repo.accounts.issue_login_key(account_id)
    account = await repo.accounts.get_by_login_key(first)
    assert str(account["id"]) == account_id
    assert account["email"] == "friend@example.com"
    assert first not in str(account)

    second = await repo.accounts.issue_login_key(account_id)
    assert await repo.accounts.get_by_login_key(first) is None
    assert await repo.accounts.get_by_login_key(second) is not None

    assert await repo.accounts.revoke_login_key(account_id)
    assert await repo.accounts.get_by_login_key(second) is None


@allure.title("Unknown accounts get no key")
async def test_unknown_account(repo) -> None:
    unknown = "00000000-0000-0000-0000-000000000000"
    assert await repo.accounts.issue_login_key(unknown) is None
    assert not await repo.accounts.revoke_login_key(unknown)


@allure.title("get_or_create reuses the newest account with the email, ignoring case")
async def test_get_or_create_reuses_newest_account(repo, async_session) -> None:
    await create_account(async_session, "dup@example.com", created_at=datetime(2025, 1, 1, tzinfo=UTC))
    newer = await create_account(async_session, "Dup@Example.com", created_at=datetime(2025, 6, 1, tzinfo=UTC))

    assert await repo.accounts.get_or_create("dup@example.com") == str(newer["id"])


@allure.title("grant_admin gives the admin role and the uncapped plan")
async def test_grant_admin(repo) -> None:
    account_id = await repo.accounts.get_or_create("max@example.com")
    await repo.accounts.grant_admin(account_id)
    account = await repo.accounts.get_by_login_key(await repo.accounts.issue_login_key(account_id))
    assert (account["is_admin"], account["plan"]) == (True, "admin")


@allure.title("User detail reports whether a link exists but never exposes the key hash")
async def test_user_detail_hides_key_hash(repo) -> None:
    account_id = await repo.accounts.get_or_create("friend@example.com")
    assert (await repo.admin.get_user_detail(account_id))["account"]["has_login_link"] is False
    await repo.accounts.issue_login_key(account_id)
    account = (await repo.admin.get_user_detail(account_id))["account"]
    assert account["has_login_link"] is True
    assert "login_key_hash" not in account


@allure.title("The migration keeps accounts, turns open invites into accounts, and downgrades cleanly")
async def test_migration_keeps_accounts_and_invites(postgres_url, async_engine) -> None:
    """Runs in its own database so the shared schema stays at head."""

    def alembic(url: str, *args: str) -> None:
        subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=Path(__file__).parents[2],
            env={**os.environ, "DATABASE_URL": url},
            check=True,
            capture_output=True,
        )

    from db.engine import create_async_engine

    async with async_engine.connect() as raw:
        admin = await raw.execution_options(isolation_level="AUTOCOMMIT")
        await admin.execute(text("CREATE DATABASE login_links_migration"))
    url = postgres_url.rsplit("/", 1)[0] + "/login_links_migration"
    alembic(url, "upgrade", "b7c8d9e0f1a2")
    scratch = create_async_engine(url)
    try:
        async with scratch.begin() as conn:
            await conn.execute(
                text("INSERT INTO accounts (supabase_user_id, email, is_admin) VALUES ('s1', 'Max@example.com', true)")
            )
            await conn.execute(
                text(
                    "INSERT INTO beta_invites (email, status) VALUES ('max@example.com', 'accepted'), "
                    "('pending@example.com', 'invited'), ('gone@example.com', 'revoked')"
                )
            )
        alembic(url, "upgrade", "c8d9e0f1a2b3")
        async with scratch.connect() as conn:
            rows = await conn.execute(text("SELECT email, is_admin, login_key_hash FROM accounts ORDER BY email"))
            assert {tuple(row) for row in rows} == {
                ("Max@example.com", True, None),
                ("pending@example.com", False, None),
            }
        alembic(url, "downgrade", "b7c8d9e0f1a2")
        async with scratch.connect() as conn:
            rows = await conn.execute(text("SELECT email FROM beta_invites"))
            assert {row.email for row in rows} == {"max@example.com", "pending@example.com"}
    finally:
        await scratch.dispose()
