"""Admin-settings store — operator-mutable key-value overrides (model and search provider).

Search settings reuse the ``admin_settings`` table under the ``search.`` key prefix: the value lives in
``model_id`` and ``provider`` holds a namespace sentinel for its NOT NULL constraint.
"""

from __future__ import annotations

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from db import tables as tbl
from db._rows import fetch_rows
from defaults.models import (
    PROVIDER_ANTHROPIC,
    PROVIDER_DEEPSEEK,
    PROVIDER_OPENAI,
    PROVIDER_OPENROUTER,
)
from research.search import PROVIDER_SEARXNG, PROVIDER_TAVILY, PROVIDER_WIKIPEDIA

ALLOWED_ROLES: frozenset[str] = frozenset(("director", "agent", "narrator"))
ALLOWED_PROVIDERS: frozenset[str] = frozenset(
    (PROVIDER_OPENAI, PROVIDER_ANTHROPIC, PROVIDER_OPENROUTER, PROVIDER_DEEPSEEK),
)
ALLOWED_SEARCH_PROVIDERS: frozenset[str] = frozenset(
    (PROVIDER_WIKIPEDIA, PROVIDER_TAVILY, PROVIDER_SEARXNG),
)
SEARCH_FIELDS: frozenset[str] = frozenset(("provider", "tavily_api_key", "searxng_base_url"))

_MODEL_KEY_PREFIX = "model."
_MODEL_ID_MAX_LENGTH = 200

_SEARCH_KEY_PREFIX = "search."
_SEARCH_NAMESPACE = "search"
_SEARCH_VALUE_MAX_LENGTH = 500


_IS_SEARCH_KEY = tbl.admin_settings.c.key.in_([f"{_SEARCH_KEY_PREFIX}{name}" for name in SEARCH_FIELDS])


async def _upsert(session: AsyncSession, key: str, provider: str, stored_value: str) -> None:
    """Insert or update one ``admin_settings`` row keyed by ``key``."""
    changes = {"provider": provider, "model_id": stored_value}
    stmt = (
        pg_insert(tbl.admin_settings)
        .values(key=key, **changes)
        .on_conflict_do_update(index_elements=["key"], set_={**changes, "updated_at": func.now()})
    )
    await session.execute(stmt)


class AdminSettingsStore:
    """Async CRUD for ``admin_settings``."""

    def __init__(self, db_session: AsyncSession) -> None:
        self._session = db_session

    async def get_model_overrides(self) -> dict[str, tuple[str, str]]:
        """Return ``{role: (provider, model_id)}`` for every stored override."""
        settings = tbl.admin_settings
        stmt = select(settings).where(settings.c.key.in_([f"{_MODEL_KEY_PREFIX}{role}" for role in ALLOWED_ROLES]))
        rows = await fetch_rows(self._session, stmt)
        return {row["key"].removeprefix(_MODEL_KEY_PREFIX): (row["provider"], row["model_id"]) for row in rows}

    async def set_model(self, role: str, provider: str, model_id: str) -> None:
        """Upsert a role → (provider, model_id) override."""
        if role not in ALLOWED_ROLES:
            raise ValueError(f"unknown role: {role}")
        if provider not in ALLOWED_PROVIDERS:
            raise ValueError(f"unknown provider: {provider}")
        if not model_id or len(model_id) > _MODEL_ID_MAX_LENGTH:
            raise ValueError(f"model_id must be 1..{_MODEL_ID_MAX_LENGTH} chars")
        await _upsert(self._session, f"{_MODEL_KEY_PREFIX}{role}", provider, model_id)

    async def search_overrides(self) -> dict[str, str]:
        """Return ``{name: value}`` for every stored search-provider setting."""
        rows = await fetch_rows(self._session, select(tbl.admin_settings).where(_IS_SEARCH_KEY))
        return {row["key"].removeprefix(_SEARCH_KEY_PREFIX): row["model_id"] for row in rows}

    async def save_search(self, name: str, setting_value: str) -> None:
        """Upsert one search-provider setting (provider / tavily_api_key / searxng_base_url)."""
        if name not in SEARCH_FIELDS:
            raise ValueError(f"unknown search field: {name}")
        if not setting_value or len(setting_value) > _SEARCH_VALUE_MAX_LENGTH:
            raise ValueError(f"search value must be 1..{_SEARCH_VALUE_MAX_LENGTH} chars")
        if name == "provider" and setting_value not in ALLOWED_SEARCH_PROVIDERS:
            raise ValueError(f"unknown search provider: {setting_value}")
        await _upsert(self._session, f"{_SEARCH_KEY_PREFIX}{name}", _SEARCH_NAMESPACE, setting_value)

    async def clear_search(self) -> None:
        """Delete every stored search-provider setting, reverting to env/defaults."""
        await self._session.execute(delete(tbl.admin_settings).where(_IS_SEARCH_KEY))
