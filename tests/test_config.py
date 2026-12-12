"""Tests for config module and defaults package exports."""

from __future__ import annotations

import allure
import pytest
from pydantic import ValidationError

from config import Config, get_api_key_for_provider, list_api_key_status, resolve_model_config
from db.repo_settings import ALLOWED_ROLES
from defaults.models import AI_MODELS, ModelConfig


pytestmark = [allure.epic("Engine & LLM Infrastructure")]

_OPENAI = "openai"
_GPT5_4_MINI = "gpt-5.4-mini"
_GPT5_4_NANO = "gpt-5.4-nano"
_GPT6_LUNA = "gpt-6-luna"


@allure.feature("Defaults & model config")
class TestDefaultsExports:
    @allure.story("AI_MODELS registry")
    @allure.title("The ModelConfig dataclass is importable from defaults.models")
    def test_modelconfig_importable(self):
        assert ModelConfig is not None

    @allure.story("AI_MODELS registry")
    @allure.title("The AI_MODELS registry is importable from defaults.models")
    def test_ai_models_importable(self):
        assert AI_MODELS is not None

    @allure.story("ModelConfig dataclass")
    @allure.title("ModelConfig constructs with explicit provider and model_id and exposes them as attributes")
    def test_modelconfig_is_dataclass(self):
        cfg = ModelConfig(provider=_OPENAI, model_id=_GPT5_4_MINI)
        assert cfg.provider == _OPENAI
        assert cfg.model_id == _GPT5_4_MINI

    @allure.story("AI_MODELS registry")
    @allure.title("AI_MODELS.{attr} is preconfigured as the OpenAI {model_id} model")
    @pytest.mark.parametrize(
        ("attr", "model_id"),
        [("gpt5_4_mini", _GPT5_4_MINI), ("gpt5_4_nano", _GPT5_4_NANO), ("gpt6_luna", _GPT6_LUNA)],
    )
    def test_ai_models_preset(self, attr, model_id):
        preset = getattr(AI_MODELS, attr)
        assert preset.provider == _OPENAI
        assert preset.model_id == model_id

    @allure.story("Role model defaults")
    @allure.title("Every agent role defaults to gpt-6-luna when no *_MODEL env var is set")
    def test_role_models_default_to_gpt6_luna(self):
        fields = Config.model_fields
        for role in ALLOWED_ROLES:
            assert fields["{0}_model".format(role)].default == _GPT6_LUNA, role


@allure.feature("Defaults & model config")
@allure.story("Provider auto-detection")
class TestResolveModelConfig:
    @allure.title("resolve_model_config routes any gpt-* model id to the openai provider")
    def test_gpt_model_resolves_to_openai(self):
        cfg = resolve_model_config(_GPT5_4_MINI)
        assert cfg.provider == _OPENAI
        assert cfg.model_id == _GPT5_4_MINI

    @allure.title("resolve_model_config routes the claude model id {model_id} to the anthropic provider")
    @pytest.mark.parametrize("model_id", ["claude-sonnet-4-20250514", "claude3"])
    def test_claude_model_resolves_to_anthropic(self, model_id):
        # "claude3" exercises the bare "claude" prefix element (not the "claude-" element):
        # a dashless id must still detect anthropic, else it falls through to the openai default.
        assert resolve_model_config(model_id).provider == "anthropic"

    @allure.title("resolve_model_config falls back to openai for unknown model id prefixes")
    def test_unknown_model_uses_openai_fallback(self):
        cfg = resolve_model_config("llama-3")
        assert cfg.provider == "openai"


@allure.feature("OpenRouter provider")
class TestOpenRouterDetection:
    @allure.story("Provider auto-detection")
    @allure.title("Model ids with OpenRouter-family prefixes resolve to the openrouter provider")
    def test_openrouter_prefixes_resolve_to_openrouter(self):
        openrouter_samples = [
            "deepseek/deepseek-chat-v3.1",
            "google/gemini-2.5-pro",
            "x-ai/grok-4-fast",
            "qwen/qwen-plus",
            "moonshotai/kimi-k2",
            "meta-llama/llama-3.3-70b-instruct",
            "mistralai/mistral-large",
        ]
        for model_id in openrouter_samples:
            resolved = resolve_model_config(model_id)
            assert resolved.provider == "openrouter", model_id
            assert resolved.model_id == model_id

    @allure.story("API-key status")
    @allure.title("list_api_key_status reports all four providers from Config values: {keys}")
    @pytest.mark.parametrize(
        "keys",
        [
            {"openai": "sk-a", "anthropic": None, "openrouter": "or-b", "deepseek": None},
            {"openai": None, "anthropic": "an-key", "openrouter": None, "deepseek": "ds-key"},
        ],
    )
    def test_list_api_key_status_reflects_config(self, keys):
        cfg = Config(**{"{0}_api_key".format(provider): key for provider, key in keys.items()})
        assert list_api_key_status(cfg) == {provider: key is not None for provider, key in keys.items()}

    @allure.story("API-key status")
    @allure.title("get_api_key_for_provider returns the OpenRouter key when requested")
    def test_get_api_key_returns_openrouter(self):
        cfg = Config(openrouter_api_key="or-key-123")
        assert get_api_key_for_provider("openrouter", cfg) == "or-key-123"

    @allure.story("API-key status")
    @allure.title("get_api_key_for_provider returns None for unknown providers")
    def test_get_api_key_unknown_provider_returns_none(self):
        assert get_api_key_for_provider("cohere", Config()) is None


@allure.feature("DeepSeek provider")
class TestDeepSeekDetection:
    @allure.story("Provider auto-detection")
    @allure.title("Bare deepseek-* model ids resolve to the native deepseek provider")
    def test_native_deepseek_prefix_resolves_to_deepseek(self):
        for model_id in ("deepseek-chat", "deepseek-reasoner"):
            resolved = resolve_model_config(model_id)
            assert resolved.provider == "deepseek", model_id
            assert resolved.model_id == model_id

    @allure.story("Provider auto-detection")
    @allure.title("Slash-prefixed deepseek/<model> ids stay routed through OpenRouter")
    def test_slash_prefixed_deepseek_stays_openrouter(self):
        resolved = resolve_model_config("deepseek/deepseek-chat-v3.1")
        assert resolved.provider == "openrouter"

    @allure.story("API-key status")
    @allure.title("get_api_key_for_provider returns the DeepSeek key when requested")
    def test_get_api_key_returns_deepseek(self):
        cfg = Config(deepseek_api_key="ds-key-123")
        assert get_api_key_for_provider("deepseek", cfg) == "ds-key-123"


@allure.feature("Defaults & model config")
@allure.story("Search provider config")
class TestSearchProviderConfig:
    @allure.title("search_provider defaults to wikipedia with no Tavily key or SearXNG URL declared")
    def test_search_defaults(self):
        fields = Config.model_fields
        assert fields["search_provider"].default == "wikipedia"
        assert fields["tavily_api_key"].default is None
        assert fields["searxng_base_url"].default is None

    @allure.title("search_provider and its credentials are overridable via constructor kwargs")
    def test_search_overrides(self):
        cfg = Config(search_provider="searxng", searxng_base_url="http://localhost:8888")
        assert cfg.search_provider == "searxng"
        assert cfg.searxng_base_url == "http://localhost:8888"


@allure.feature("Defaults & model config")
@allure.story("Story poster config")
class TestPosterConfig:
    @allure.title(
        "Poster illustrations default off, on gpt-image-2.5-flare at medium quality, three per player per day"
    )
    def test_poster_defaults(self):
        fields = Config.model_fields
        assert fields["poster_images_enabled"].default is False
        assert fields["poster_image_model"].default == "gpt-image-2.5-flare"
        assert fields["poster_image_quality"].default == "medium"
        assert fields["poster_daily_image_quota"].default == 3

    @allure.title("The poster daily quota accepts zero and rejects negatives")
    def test_poster_quota_bounds(self):
        assert Config(poster_daily_image_quota=0).poster_daily_image_quota == 0
        with pytest.raises(ValidationError):
            Config(poster_daily_image_quota=-1)
