"""Admin endpoints for API-key status, per-role model overrides, and the search provider.

Both are persisted in ``admin_settings`` and consumed by engine builds via :mod:`engine.factory`.
"""

from __future__ import annotations

import inspect
from typing import Any

from fastapi import Request, Response
from pydantic import BaseModel, StrictStr, ValidationInfo, field_validator

from config import Config, get_api_key_for_provider, list_api_key_status, resolve_model_config
from db import repo_settings
from defaults.models import AI_MODELS, ModelConfig
from interfaces.admin import route_helpers as helpers
from research.search import PROVIDER_SEARXNG, PROVIDER_TAVILY


class SetModelRequest(BaseModel):
    """Body of ``POST /settings/models``: a known role, a known provider, and a non-blank model id."""

    role: StrictStr
    provider: StrictStr
    model_id: StrictStr

    @field_validator("role", "provider", "model_id")
    @classmethod
    def _known_and_non_blank(cls, field_value: str, ctx: ValidationInfo) -> str:
        allowed = {"role": repo_settings.ALLOWED_ROLES, "provider": repo_settings.ALLOWED_PROVIDERS}.get(
            str(ctx.field_name)
        )
        if (allowed is not None and field_value not in allowed) or not field_value.strip():
            raise ValueError(f"invalid {ctx.field_name}")
        return field_value.strip()


class SetSearchRequest(BaseModel):
    """Body of ``POST /settings/search``: a known provider plus optional credentials (blank means unset)."""

    provider: StrictStr
    tavily_api_key: StrictStr | None = None
    searxng_base_url: StrictStr | None = None

    @field_validator("provider")
    @classmethod
    def _known_provider(cls, provider: str) -> str:
        if provider not in repo_settings.ALLOWED_SEARCH_PROVIDERS:
            raise ValueError("invalid provider")
        return provider

    @field_validator("tavily_api_key", "searxng_base_url")
    @classmethod
    def _blank_is_unset(cls, credential: str | None) -> str | None:
        return (credential or "").strip() or None


def _build_catalog() -> list[dict[str, str]]:
    """Serialize every ``ModelConfig`` on :data:`AI_MODELS` into a catalog list, alphabetically."""
    members = inspect.getmembers(AI_MODELS, predicate=lambda member: isinstance(member, ModelConfig))
    return [{"provider": entry.provider, "model_id": entry.model_id} for _, entry in members]


def _role_entry(role: str, stored: tuple[str, str] | None, cfg: Config) -> dict[str, str]:
    """Describe one role's effective model: the DB override if stored, else the env default."""
    if stored:
        return {"provider": stored[0], "model_id": stored[1], "source": "db"}
    env_model = resolve_model_config(getattr(cfg, f"{role}_model"))
    return {"provider": env_model.provider, "model_id": env_model.model_id, "source": "env"}


async def get_keys(request: Request) -> dict[str, bool]:
    """Report ``{provider: bool}`` — whether each provider's API key is set."""
    return list_api_key_status(helpers.get_cfg(request))


async def get_models(request: Request) -> dict[str, Any]:
    """Report current effective model per role plus the UI catalog."""
    cfg = helpers.get_cfg(request)
    async with helpers.open_repo(request) as repo:
        db_overrides = await repo.settings.get_model_overrides()
    roles = {role: _role_entry(role, db_overrides.get(role), cfg) for role in repo_settings.ALLOWED_ROLES}
    return {"roles": roles, "catalog": _build_catalog()}


async def set_model(request: Request) -> Any:
    """Upsert a per-role model override, rejecting providers without a key."""
    body = await helpers.parse_body(request, SetModelRequest, "invalid {0}".format)
    if isinstance(body, Response):
        return body
    if not get_api_key_for_provider(body.provider, helpers.get_cfg(request)):
        return helpers.error_response(f"no api key configured for provider {body.provider}", 409)
    async with helpers.open_repo(request) as repo:
        try:
            await repo.settings.set_model(body.role, body.provider, body.model_id)
        except ValueError as exc:
            return helpers.error_response(str(exc), 400)
    return {"ok": True, **body.model_dump()}


def missing_search_credential(provider: str, tavily_key: str | None, searxng_url: str | None) -> str | None:
    """Return an error message when the chosen provider lacks its required credential."""
    if provider == PROVIDER_TAVILY and not tavily_key:
        return "tavily_api_key required for tavily"
    if provider == PROVIDER_SEARXNG and not searxng_url:
        return "searxng_base_url required for searxng"
    return None


async def get_search(request: Request) -> dict[str, Any]:
    """Report the effective search provider; the Tavily key is never echoed, only whether one is set."""
    cfg = helpers.get_cfg(request)
    async with helpers.open_repo(request) as repo:
        stored = await repo.settings.search_overrides()
    return {
        "provider": stored.get("provider") or cfg.search_provider,
        "source": "db" if stored.get("provider") else "env",
        "providers": sorted(repo_settings.ALLOWED_SEARCH_PROVIDERS),
        "tavily_api_key_set": bool(stored.get("tavily_api_key") or cfg.tavily_api_key),
        "searxng_base_url": stored.get("searxng_base_url") or cfg.searxng_base_url or "",
    }


async def set_search(request: Request) -> Any:
    """Upsert the search provider and its credentials, rejecting a provider whose credential is absent."""
    body = await helpers.parse_body(
        request,
        SetSearchRequest,
        lambda field: "invalid provider" if field == "provider" else "credentials must be strings",
    )
    if isinstance(body, Response):
        return body
    async with helpers.open_repo(request) as repo:
        stored = await repo.settings.search_overrides()
        problem = missing_search_credential(
            body.provider,
            body.tavily_api_key or stored.get("tavily_api_key"),
            body.searxng_base_url or stored.get("searxng_base_url"),
        )
        if problem:
            return helpers.error_response(problem, 400)
        await repo.settings.save_search("provider", body.provider)
        if body.tavily_api_key:
            await repo.settings.save_search("tavily_api_key", body.tavily_api_key)
        if body.searxng_base_url:
            await repo.settings.save_search("searxng_base_url", body.searxng_base_url)
    return {"ok": True, "provider": body.provider}


async def clear_search(request: Request) -> dict[str, bool]:
    """Delete all stored search settings, reverting to the env/default provider."""
    async with helpers.open_repo(request) as repo:
        await repo.settings.clear_search()
    return {"ok": True}
