"""Admin-settings store — operator-mutable key-value overrides.

Holds per-role model overrides and the operator-managed search-provider
settings. Kept outside ``repo_admin`` because that module is read-only;
writes live here.

The search provider selection and its credentials are persisted in the same
generic ``admin_settings`` key/value table as the model overrides, under the
``search.`` key prefix (no migration): the value lives in the ``model_id``
column and the ``provider`` column carries a namespace sentinel to satisfy its
NOT NULL constraint. Unlike model API keys (which stay in env), the operator
chose to keep the Tavily key / SearXNG URL here so they are fully manageable —
including deletion — from the admin dashboard.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from db import tables as tbl
from defaults.models import (
    PROVIDER_ANTHROPIC,
    PROVIDER_DEEPSEEK,
    PROVIDER_OPENAI,
    PROVIDER_OPENROUTER,
)
from research.search import PROVIDER_SEARXNG, PROVIDER_TAVILY, PROVIDER_WIKIPEDIA

_COL_KEY = "key"
_COL_PROVIDER = "provider"
_COL_VALUE = "model_id"
_COL_UPDATED_AT = "updated_at"

ALLOWED_ROLES: frozenset[str] = frozenset(("director", "agent", "narrator", "dramaturge"))
ALLOWED_PROVIDERS: frozenset[str] = frozenset(
    (PROVIDER_OPENAI, PROVIDER_ANTHROPIC, PROVIDER_OPENROUTER, PROVIDER_DEEPSEEK),
)
ALLOWED_SEARCH_PROVIDERS: frozenset[str] = frozenset(
    (PROVIDER_WIKIPEDIA, PROVIDER_TAVILY, PROVIDER_SEARXNG),
)
SEARCH_FIELDS: frozenset[str] = frozenset((_COL_PROVIDER, "tavily_api_key", "searxng_base_url"))

_MODEL_KEY_PREFIX = "model."
_MODEL_ID_MAX_LENGTH = 200

_SEARCH_KEY_PREFIX = "search."
_SEARCH_NAMESPACE = "search"
_SEARCH_VALUE_MAX_LENGTH = 500


def _model_key(role: str) -> str:
    return "{0}{1}".format(_MODEL_KEY_PREFIX, role)


def _search_key(name: str) -> str:
    return "{0}{1}".format(_SEARCH_KEY_PREFIX, name)


def _row_to_override(row: Any) -> tuple[str, tuple[str, str]]:
    role = row[_COL_KEY][len(_MODEL_KEY_PREFIX) :]
    return role, (row[_COL_PROVIDER], row[_COL_VALUE])


def _validate_model_override(role: str, provider: str, model_id: str) -> None:
    if role not in ALLOWED_ROLES:
        raise ValueError("unknown role: {0}".format(role))
    if provider not in ALLOWED_PROVIDERS:
        raise ValueError("unknown provider: {0}".format(provider))
    if not model_id or len(model_id) > _MODEL_ID_MAX_LENGTH:
        raise ValueError("model_id must be 1..{0} chars".format(_MODEL_ID_MAX_LENGTH))


def _validate_search_field(name: str, setting_value: str) -> None:
    if name not in SEARCH_FIELDS:
        raise ValueError("unknown search field: {0}".format(name))
    if not setting_value or len(setting_value) > _SEARCH_VALUE_MAX_LENGTH:
        raise ValueError("search value must be 1..{0} chars".format(_SEARCH_VALUE_MAX_LENGTH))
    if name == _COL_PROVIDER and setting_value not in ALLOWED_SEARCH_PROVIDERS:
        raise ValueError("unknown search provider: {0}".format(setting_value))


def _key_in_search():
    """SQL predicate matching every stored ``search.*`` key."""
    keys = [_search_key(name) for name in SEARCH_FIELDS]
    return tbl.admin_settings.c.key.in_(keys)


async def _upsert(session: AsyncSession, stored_key: str, provider: str, stored_value: str) -> None:
    """Insert or update one ``admin_settings`` row keyed by ``stored_key``."""
    payload = {_COL_KEY: stored_key, _COL_PROVIDER: provider, _COL_VALUE: stored_value}
    stmt = pg_insert(tbl.admin_settings).values(**payload)
    stmt = stmt.on_conflict_do_update(
        index_elements=[_COL_KEY],
        set_={_COL_PROVIDER: provider, _COL_VALUE: stored_value, _COL_UPDATED_AT: func.now()},
    )
    await session.execute(stmt)


class AdminSettingsStore:
    """Async CRUD for ``admin_settings``."""

    def __init__(self, db_session: AsyncSession) -> None:
        self._session = db_session

    async def get_model_overrides(self) -> dict[str, tuple[str, str]]:
        """Return ``{role: (provider, model_id)}`` for every stored override."""
        role_keys = tuple(_model_key(role) for role in ALLOWED_ROLES)
        stmt = select(
            tbl.admin_settings.c.key,
            tbl.admin_settings.c.provider,
            tbl.admin_settings.c.model_id,
        ).where(tbl.admin_settings.c.key.in_(role_keys))
        query_result = await self._session.execute(stmt)
        return dict(_row_to_override(row) for row in query_result.mappings().all())

    async def set_model(self, role: str, provider: str, model_id: str) -> None:
        """Upsert a role → (provider, model_id) override."""
        _validate_model_override(role, provider, model_id)
        await _upsert(self._session, _model_key(role), provider, model_id)

    async def search_overrides(self) -> dict[str, str]:
        """Return ``{name: value}`` for every stored search-provider setting."""
        stmt = select(tbl.admin_settings.c.key, tbl.admin_settings.c.model_id)
        stmt = stmt.where(_key_in_search())
        query_result = await self._session.execute(stmt)
        mapping: dict[str, str] = {}
        for row in query_result.mappings().all():
            mapping[row[_COL_KEY][len(_SEARCH_KEY_PREFIX) :]] = row[_COL_VALUE]
        return mapping

    async def save_search(self, name: str, setting_value: str) -> None:
        """Upsert one search-provider setting (provider / tavily_api_key / searxng_base_url)."""
        _validate_search_field(name, setting_value)
        await _upsert(self._session, _search_key(name), _SEARCH_NAMESPACE, setting_value)

    async def clear_search(self) -> None:
        """Delete every stored search-provider setting, reverting to env/defaults."""
        await self._session.execute(delete(tbl.admin_settings).where(_key_in_search()))
