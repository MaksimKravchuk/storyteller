"""Centralised configuration loaded from environment / .env file."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from defaults.models import (
    AI_MODELS,
    PROVIDER_ANTHROPIC,
    PROVIDER_DEEPSEEK,
    PROVIDER_OPENAI,
    PROVIDER_OPENROUTER,
    ModelConfig,
)

_DEFAULT_ROLE_MODEL = AI_MODELS.gpt6_luna.model_id

_OPENROUTER_PREFIXES = (
    "deepseek/",
    "google/",
    "x-ai/",
    "qwen/",
    "moonshotai/",
    "meta-llama/",
    "mistralai/",
)


class Config(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).parent / ".env",  # not CWD: the process may start anywhere
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # API keys (None means the SDK will try its own env-var fallback)
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    openrouter_api_key: str | None = None
    deepseek_api_key: str | None = None

    # World-research backend: ``wikipedia``, ``tavily`` (needs the key) or ``searxng`` (needs the URL).
    # A missing key or URL raises at engine construction instead of falling back to Wikipedia.
    search_provider: str = "wikipedia"
    tavily_api_key: str | None = None
    searxng_base_url: str | None = None

    # Model selection per agent role
    director_model: str = _DEFAULT_ROLE_MODEL
    agent_model: str = _DEFAULT_ROLE_MODEL
    narrator_model: str = _DEFAULT_ROLE_MODEL

    web_port: int = Field(default=8070, ge=1, le=65535)

    # Supabase Auth / beta gate. The defaults keep the local anonymous-cookie mode.
    supabase_url: str | None = None
    supabase_publishable_key: str | None = None
    supabase_anon_key: str | None = None
    supabase_key: str | None = None
    supabase_jwks_url: str | None = None
    supabase_jwt_audience: str = "authenticated"
    supabase_jwt_issuer: str | None = None
    beta_auth_required: bool = False
    beta_invite_gate_enabled: bool = True

    # Beta limits, checked before web gameplay spends LLM money.
    beta_enabled: bool = True
    beta_kill_message: str = "Storyteller beta is paused while we tune the experience. Please try again later."
    beta_daily_turn_quota: int = Field(default=20, ge=0)
    beta_weekly_turn_quota: int = Field(default=50, ge=0)
    beta_max_active_games: int = Field(default=3, ge=0)
    beta_global_budget_usd: str = "50"
    model_pricing_json: str | None = None

    # Painted posters (ADR-0020) are paid image calls, capped per player per rolling 24 hours.
    # Price the image model via ``MODEL_PRICING_JSON`` so it counts toward the beta budget.
    poster_images_enabled: bool = False
    poster_image_model: str = "gpt-image-2.5-flare"
    poster_image_quality: str = "medium"
    poster_daily_image_quota: int = Field(default=3, ge=0)

    # Moderation of player input and narrator output. The OpenAI moderation API needs ``openai_api_key``;
    # the prompt-injection heuristic is always on. Thresholds are ``NONE`` / ``LOW`` / ``MEDIUM`` / ``HIGH``;
    # an unknown value logs a warning and falls back (``safety.result.ModerationThresholds``).
    safety_enabled: bool = True
    safety_threshold_violence: str = "HIGH"
    safety_threshold_sexual: str = "HIGH"
    safety_threshold_sexual_minors: str = "LOW"
    safety_threshold_harassment: str = "HIGH"
    safety_threshold_hate: str = "MEDIUM"
    safety_threshold_self_harm: str = "MEDIUM"
    safety_threshold_illicit: str = "HIGH"
    safety_threshold_prompt_injection: str = "MEDIUM"
    # Per-request override for accounts that opted into 18+ (see safety.moderator); server-wide when set in env.
    safety_mature_content: bool = False

    @property
    def public_supabase_key(self) -> str | None:
        """Return the browser-safe Supabase key, preferring modern naming."""
        return self.supabase_publishable_key or self.supabase_anon_key or self.supabase_key


def load_config() -> Config:
    """Load configuration; env vars win over the ``.env`` file, which wins over the defaults."""
    return Config()


def _detect_provider(model_id: str) -> str:
    """Guess the provider from the model name; unknown names count as OpenAI."""
    model_lower = model_id.lower()
    if model_lower.startswith(_OPENROUTER_PREFIXES):
        return PROVIDER_OPENROUTER
    if model_lower.startswith("deepseek-"):
        return PROVIDER_DEEPSEEK
    if model_lower.startswith("claude"):
        return PROVIDER_ANTHROPIC
    return PROVIDER_OPENAI


def resolve_model_config(model_id: str) -> ModelConfig:
    """Build a ``ModelConfig`` with the provider detected from the model name and default sampling."""
    return ModelConfig(provider=_detect_provider(model_id), model_id=model_id)


def provider_api_keys(config: Config) -> dict[str, str | None]:
    return {
        PROVIDER_OPENAI: config.openai_api_key,
        PROVIDER_ANTHROPIC: config.anthropic_api_key,
        PROVIDER_OPENROUTER: config.openrouter_api_key,
        PROVIDER_DEEPSEEK: config.deepseek_api_key,
    }


def get_api_key_for_provider(provider: str, config: Config) -> str | None:
    return provider_api_keys(config).get(provider)


def list_api_key_status(config: Config) -> dict[str, bool]:
    return {provider: bool(api_key) for provider, api_key in provider_api_keys(config).items()}
