"""Factory functions to create a GameEngine from Config.

Admin-panel overrides (per-role models, search provider) persisted in ``admin_settings`` win over
env defaults; anything unset falls back to ``Config``.
"""

from __future__ import annotations

import dataclasses
import functools
from typing import TYPE_CHECKING, Any

from config import Config, provider_api_keys, resolve_model_config
from defaults.models import ModelConfig
from engine.game_engine import GameEngine
from research.search import create_search_client
from safety.moderator import build_moderator

if TYPE_CHECKING:
    from db.repository import GameRepository


@dataclasses.dataclass(frozen=True)
class SearchSettings:
    """Operator-chosen search provider + credentials (any field may be unset)."""

    provider: str | None = None
    tavily_api_key: str | None = None
    searxng_base_url: str | None = None


async def load_search_override(repo: "GameRepository") -> SearchSettings:
    """Read DB search settings into a :class:`SearchSettings`; missing rows leave fields ``None``."""
    stored = await repo.settings.search_overrides()
    return SearchSettings(
        provider=stored.get("provider"),
        tavily_api_key=stored.get("tavily_api_key"),
        searxng_base_url=stored.get("searxng_base_url"),
    )


async def load_role_overrides(
    repo: "GameRepository",
) -> dict[str, ModelConfig]:
    """Read DB role overrides as a role -> ``ModelConfig`` map; missing rows mean no override."""
    stored = await repo.settings.get_model_overrides()
    return {role: ModelConfig(*provider_and_model) for role, provider_and_model in stored.items()}


def _role_model(
    cfg: Config,
    role: str,
    overrides: dict[str, ModelConfig] | None,
    temperatures: dict[str, float],
) -> ModelConfig:
    """Return a role's ModelConfig: DB override, else ``cfg.<role>_model``; then any pinned temperature."""
    pinned = (overrides or {}).get(role)
    model_config = resolve_model_config(getattr(cfg, f"{role}_model")) if pinned is None else pinned
    temperature = temperatures.get(role)
    if temperature is None:
        return model_config
    return dataclasses.replace(model_config, temperature=temperature)


def _resolve_search_client(cfg: Config, search_override: SearchSettings | None) -> Any:
    """Build the search client; a DB ``search_override`` provider wins, unset credentials fall back to env."""
    provider = cfg.search_provider
    tavily_api_key = cfg.tavily_api_key
    searxng_base_url = cfg.searxng_base_url
    if search_override is not None and search_override.provider:
        provider = search_override.provider
        tavily_api_key = search_override.tavily_api_key or tavily_api_key
        searxng_base_url = search_override.searxng_base_url or searxng_base_url
    return create_search_client(provider, tavily_api_key=tavily_api_key, searxng_base_url=searxng_base_url)


def create_engine(
    cfg: Config,
    language: str = "English",
    overrides: dict[str, ModelConfig] | None = None,
    *,
    temperature_override: dict[str, float] | None = None,
    search_override: SearchSettings | None = None,
) -> GameEngine:
    """Build a GameEngine from application config.

    ``overrides`` (from :func:`load_role_overrides`) wins over ``cfg.<role>_model``.
    ``temperature_override`` is for the benchmark harness only; production callers must not pass it.
    """
    role_model = functools.partial(_role_model, cfg, overrides=overrides, temperatures=temperature_override or {})
    return GameEngine(
        director_model=role_model("director"),
        agent_model=role_model("agent"),
        narrator_model=role_model("narrator"),
        dramaturge_model=role_model("dramaturge") if cfg.dramaturge_enabled else None,
        api_keys=provider_api_keys(cfg),
        language=language,
        moderator=build_moderator(cfg),
        search_client=_resolve_search_client(cfg, search_override),
    )
