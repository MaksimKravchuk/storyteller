"""Factory functions to create a GameEngine from Config.

Also bridges persisted admin settings into engine construction: the admin
panel stores per-role model overrides and the operator's search provider
(plus credentials) in ``admin_settings``; :func:`load_role_overrides` and
:func:`load_search_override` read them so a new or restored engine follows
the current admin choice, falling back to env defaults for anything unset.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any

from config import Config, resolve_model_config
from defaults.models import (
    PROVIDER_ANTHROPIC,
    PROVIDER_DEEPSEEK,
    PROVIDER_OPENAI,
    PROVIDER_OPENROUTER,
    ModelConfig,
)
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
    """Read DB search settings into a :class:`SearchSettings`.

    Missing rows leave fields ``None``; the engine factory then falls back to
    the ``cfg.search_*`` env defaults for whatever is unset.
    """
    stored = await repo.settings.search_overrides()
    return SearchSettings(
        provider=stored.get("provider"),
        tavily_api_key=stored.get("tavily_api_key"),
        searxng_base_url=stored.get("searxng_base_url"),
    )


async def load_role_overrides(
    repo: "GameRepository",
) -> dict[str, ModelConfig]:
    """Read DB role overrides and wrap them into ``ModelConfig`` objects.

    Returns a dict keyed by role (``director``/``agent``/``narrator``/
    ``dramaturge``); missing rows mean no override (caller falls back to
    ``cfg.<role>_model``). Temperature and max_tokens use ``ModelConfig`` defaults.
    """
    stored = await repo.settings.get_model_overrides()
    overrides: dict[str, ModelConfig] = {}
    for role, (provider, model_id) in stored.items():
        overrides[role] = ModelConfig(provider=provider, model_id=model_id)
    return overrides


def _resolve_model(
    role: str,
    env_model_id: str,
    cfg: Config,
    overrides: dict[str, ModelConfig] | None,
) -> ModelConfig:
    """Return the ModelConfig for a role, preferring overrides over env defaults."""
    if overrides is not None:
        pinned = overrides.get(role)
        if pinned is not None:
            return pinned
    return resolve_model_config(env_model_id)


def _apply_temperature(model_config: ModelConfig, temperature: float | None) -> ModelConfig:
    """Return a new ModelConfig with the given temperature, or unchanged if None."""
    if temperature is None:
        return model_config
    return dataclasses.replace(model_config, temperature=temperature)


def _resolve_search_client(cfg: Config, search_override: SearchSettings | None) -> Any:
    """Build the search client, letting a DB ``search_override`` win over env.

    The override (from :func:`load_search_override`)
    supplies the provider and, when present, its credentials; anything it
    leaves unset falls back to the ``cfg.search_*`` env defaults.
    """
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

    ``overrides`` is an optional role→ModelConfig map (typically produced
    by :func:`load_role_overrides`) that wins over
    ``cfg.<role>_model`` env defaults. Callers that don't have a repo
    handy (CLI one-shot, tests) can omit it for env-only behaviour.

    ``temperature_override`` is an optional role→float map used exclusively
    by the benchmark harness to pin temperature and reduce run-to-run variance.
    Production callers must not pass it — omitting it preserves the temperature
    each ``ModelConfig`` carries from ``config.py``.
    """
    temps = temperature_override or {}
    api_keys = {
        PROVIDER_OPENAI: cfg.openai_api_key,
        PROVIDER_ANTHROPIC: cfg.anthropic_api_key,
        PROVIDER_OPENROUTER: cfg.openrouter_api_key,
        PROVIDER_DEEPSEEK: cfg.deepseek_api_key,
    }
    search_client = _resolve_search_client(cfg, search_override)
    return GameEngine(
        director_model=_apply_temperature(
            _resolve_model("director", cfg.director_model, cfg, overrides),
            temps.get("director"),
        ),
        agent_model=_apply_temperature(
            _resolve_model("agent", cfg.agent_model, cfg, overrides),
            temps.get("agent"),
        ),
        narrator_model=_apply_temperature(
            _resolve_model("narrator", cfg.narrator_model, cfg, overrides),
            temps.get("narrator"),
        ),
        dramaturge_model=_apply_temperature(
            _resolve_model("dramaturge", cfg.dramaturge_model, cfg, overrides),
            temps.get("dramaturge"),
        )
        if cfg.dramaturge_enabled
        else None,
        api_keys=api_keys,
        language=language,
        moderator=build_moderator(cfg),
        search_client=search_client,
    )
