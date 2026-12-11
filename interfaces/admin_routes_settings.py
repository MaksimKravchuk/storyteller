"""Admin endpoints for API-key status, per-role model overrides, and the search provider.

The model overrides and the search provider selection (plus its credentials) are persisted in
``admin_settings`` and consumed by new-game engine builds; the search side is read through
:func:`engine.search_settings.load_search_override`.
"""

from __future__ import annotations

import inspect
from types import MappingProxyType
from typing import Any, Mapping

from fastapi import Request, Response
from pydantic import BaseModel, StrictStr, ValidationInfo, field_validator

from config import Config, get_api_key_for_provider, list_api_key_status, resolve_model_config
from db import repo_settings
from db.repo_settings_search import ALLOWED_SEARCH_PROVIDERS
from defaults.models import AI_MODELS, ModelConfig
from interfaces import admin_route_helpers as helpers
from research.search import PROVIDER_SEARXNG, PROVIDER_TAVILY

_HTTP_BAD_REQUEST = 400
_HTTP_CONFLICT = 409

_ROLE_TO_ENV_FIELD: Mapping[str, str] = MappingProxyType(
    {
        "director": "director_model",
        "agent": "agent_model",
        "narrator": "narrator_model",
        "dramaturge": "dramaturge_model",
    },
)
_ALLOWED_BY_FIELD: Mapping[str, frozenset[str]] = MappingProxyType(
    {"role": repo_settings.ALLOWED_ROLES, "provider": repo_settings.ALLOWED_PROVIDERS},
)

FIELD_PROVIDER = "provider"
_SOURCE = "source"
_StoredModel = tuple[str, str]
FIELD_MODEL_ID = "model_id"
FIELD_TAVILY_API_KEY = "tavily_api_key"
FIELD_SEARXNG_BASE_URL = "searxng_base_url"


class SetModelRequest(BaseModel):
    """Body of ``POST /settings/models``: a known role, a known provider, and a non-blank model id."""

    role: StrictStr
    provider: StrictStr
    model_id: StrictStr

    @field_validator("role", "provider", FIELD_MODEL_ID)
    @classmethod
    def _known_and_non_blank(cls, field_value: str, ctx: ValidationInfo) -> str:
        allowed = _ALLOWED_BY_FIELD.get(str(ctx.field_name))
        if (allowed is not None and field_value not in allowed) or not field_value.strip():
            raise ValueError("invalid {0}".format(ctx.field_name))
        return field_value.strip()


class SetSearchRequest(BaseModel):
    """Body of ``POST /settings/search``: a known provider plus optional credentials (blank means unset)."""

    provider: StrictStr
    tavily_api_key: StrictStr | None = None
    searxng_base_url: StrictStr | None = None

    @field_validator(FIELD_PROVIDER)
    @classmethod
    def _known_provider(cls, provider: str) -> str:
        if provider not in ALLOWED_SEARCH_PROVIDERS:
            raise ValueError("invalid provider")
        return provider

    @field_validator(FIELD_TAVILY_API_KEY, FIELD_SEARXNG_BASE_URL)
    @classmethod
    def _blank_is_unset(cls, credential: str | None) -> str | None:
        return (credential or "").strip() or None


def build_catalog() -> list[dict[str, str]]:
    """Serialize :data:`AI_MODELS` into a UI-friendly catalog list.

    Auto-discovers every ``ModelConfig`` declared on :class:`AI_MODELS` so
    new entries appear in the admin UI without a parallel update here.
    Order is alphabetical (``inspect.getmembers``).
    """
    members = inspect.getmembers(AI_MODELS, predicate=lambda member: isinstance(member, ModelConfig))
    return [{FIELD_PROVIDER: entry.provider, FIELD_MODEL_ID: entry.model_id} for _, entry in members]


def _role_entry(role: str, stored: _StoredModel | None, cfg: Config) -> dict[str, str]:
    """Describe one role's effective model: the DB override if stored, else the env default."""
    if stored:
        return {FIELD_PROVIDER: stored[0], FIELD_MODEL_ID: stored[1], _SOURCE: "db"}
    env_model = resolve_model_config(getattr(cfg, _ROLE_TO_ENV_FIELD[role]))
    return {FIELD_PROVIDER: env_model.provider, FIELD_MODEL_ID: env_model.model_id, _SOURCE: "env"}


def merge_role_entries(
    db_overrides: dict[str, _StoredModel],
    cfg: Config,
) -> dict[str, dict[str, str]]:
    """Blend DB overrides on top of env defaults for every known role."""
    return {role: _role_entry(role, db_overrides.get(role), cfg) for role in repo_settings.ALLOWED_ROLES}


async def get_keys(request: Request) -> dict[str, bool]:
    """Report ``{provider: bool}`` — whether each provider's API key is set."""
    return list_api_key_status(helpers.get_cfg(request))


async def get_models(request: Request) -> dict[str, Any]:
    """Report current effective model per role plus the UI catalog."""
    cfg = helpers.get_cfg(request)
    async with helpers.open_repo(request) as repo:
        db_overrides = await repo.settings.get_model_overrides()
    return {"roles": merge_role_entries(db_overrides, cfg), "catalog": build_catalog()}


async def _write_override(request: Request, body: SetModelRequest) -> Any:
    """Persist the override and return the success payload, or a 4xx response."""
    if not get_api_key_for_provider(body.provider, helpers.get_cfg(request)):
        return helpers.error_response(
            "no api key configured for provider {0}".format(body.provider),
            _HTTP_CONFLICT,
        )
    async with helpers.open_repo(request) as repo:
        try:
            await repo.settings.set_model(body.role, body.provider, body.model_id)
        except ValueError as exc:
            return helpers.error_response(str(exc), _HTTP_BAD_REQUEST)
    return {"ok": True, **body.model_dump()}


async def set_model(request: Request) -> Any:
    """Upsert a per-role model override, rejecting providers without a key."""
    parsed = await helpers.parse_body(request, SetModelRequest, "invalid {0}".format)
    return parsed if isinstance(parsed, Response) else await _write_override(request, parsed)


def missing_search_credential(provider: str, tavily_key: str | None, searxng_url: str | None) -> str | None:
    """Return an error message when the chosen provider lacks its required credential."""
    if provider == PROVIDER_TAVILY and not tavily_key:
        return "{0} required for tavily".format(FIELD_TAVILY_API_KEY)
    if provider == PROVIDER_SEARXNG and not searxng_url:
        return "{0} required for searxng".format(FIELD_SEARXNG_BASE_URL)
    return None


def build_search_view(stored: dict[str, str], cfg: Any) -> dict[str, Any]:
    """Build the masked admin view: provider + source + credential presence.

    The Tavily API key is never echoed back — only whether one is configured.
    The SearXNG base URL is not a secret, so it is returned in clear.
    """
    return {
        FIELD_PROVIDER: stored.get(FIELD_PROVIDER) or cfg.search_provider,
        _SOURCE: "db" if stored.get(FIELD_PROVIDER) else "env",
        "providers": sorted(ALLOWED_SEARCH_PROVIDERS),
        "tavily_api_key_set": bool(stored.get(FIELD_TAVILY_API_KEY) or cfg.tavily_api_key),
        FIELD_SEARXNG_BASE_URL: stored.get(FIELD_SEARXNG_BASE_URL) or cfg.searxng_base_url or "",
    }


async def get_search(request: Request) -> dict[str, Any]:
    """Report the effective search provider, its source, and credential presence."""
    cfg = helpers.get_cfg(request)
    async with helpers.open_repo(request) as repo:
        stored = await repo.settings.search_overrides()
    return build_search_view(stored, cfg)


async def _write_search(request: Request, body: SetSearchRequest) -> Any:
    """Persist the selection, rejecting a provider whose credential is absent."""
    async with helpers.open_repo(request) as repo:
        stored = await repo.settings.search_overrides()
        problem = missing_search_credential(
            body.provider,
            body.tavily_api_key or stored.get(FIELD_TAVILY_API_KEY),
            body.searxng_base_url or stored.get(FIELD_SEARXNG_BASE_URL),
        )
        if problem:
            return helpers.error_response(problem, _HTTP_BAD_REQUEST)
        await repo.settings.save_search(FIELD_PROVIDER, body.provider)
        if body.tavily_api_key:
            await repo.settings.save_search(FIELD_TAVILY_API_KEY, body.tavily_api_key)
        if body.searxng_base_url:
            await repo.settings.save_search(FIELD_SEARXNG_BASE_URL, body.searxng_base_url)
    return {"ok": True, FIELD_PROVIDER: body.provider}


async def set_search(request: Request) -> Any:
    """Upsert the search provider and its credentials."""
    parsed = await helpers.parse_body(
        request,
        SetSearchRequest,
        lambda field: "invalid provider" if field == FIELD_PROVIDER else "credentials must be strings",
    )
    return parsed if isinstance(parsed, Response) else await _write_search(request, parsed)


async def clear_search(request: Request) -> dict[str, bool]:
    """Delete all stored search settings, reverting to the env/default provider."""
    async with helpers.open_repo(request) as repo:
        await repo.settings.clear_search()
    return {"ok": True}
