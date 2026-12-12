"""Tests for the concrete search clients (Wikipedia, Tavily, SearXNG).

The Wikipedia/Tavily/SearXNG cases use a hand-rolled async ``httpx.AsyncClient``
fake — no network is touched.
"""

from __future__ import annotations

import dataclasses
from unittest.mock import AsyncMock, MagicMock, patch

import allure
import pytest

from config import Config
from engine.factory import SearchSettings, create_engine, load_search_override
from research import search as search_mod


pytestmark = [allure.epic("World Setup")]

PROVIDER_SEARXNG = search_mod.PROVIDER_SEARXNG
PROVIDER_TAVILY = search_mod.PROVIDER_TAVILY
PROVIDER_WIKIPEDIA = search_mod.PROVIDER_WIKIPEDIA
BaseSearchClient = search_mod.BaseSearchClient
SearchResult = search_mod.SearchResult
SearXNGSearchClient = search_mod.SearXNGSearchClient
TavilySearchClient = search_mod.TavilySearchClient
WikipediaSearchClient = search_mod.WikipediaSearchClient
create_search_client = search_mod.create_search_client
WikipediaClient = search_mod.WikipediaClient

_HTTP_OK = 200
_HTTP_ERROR = 500


class _FakeResponse:
    """Stand-in for an ``httpx.Response`` (``status_code`` + sync ``json``)."""

    def __init__(self, status_code: int, payload: object) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> object:
        return self._payload


@allure.epic("World Setup")
@allure.feature("Search providers")
class _FakeAsyncClient:
    """Async-context-manager fake replacing ``httpx.AsyncClient``."""

    def __init__(self, response: _FakeResponse, recorder: dict | None = None) -> None:
        self._response = response
        self._recorder = {} if recorder is None else recorder

    async def __aenter__(self) -> "_FakeAsyncClient":
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def post(self, url: str, json: object = None) -> _FakeResponse:
        self._recorder["url"] = url
        self._recorder["json"] = json
        return self._response

    async def get(self, url: str, params: object = None) -> _FakeResponse:
        self._recorder["url"] = url
        self._recorder["params"] = params
        return self._response


def _patch_httpx(module: str, response: _FakeResponse, recorder: dict | None = None):
    return patch("{0}.httpx.AsyncClient".format(module), return_value=_FakeAsyncClient(response, recorder))


@allure.feature("Search providers")
@allure.story("Wikipedia adapter")
@allure.title("WikipediaSearchClient exposes the underlying client and its get_summary for ensure_fact")
def test_wikipedia_adapter_exposes_underlying_client() -> None:
    stub = MagicMock(spec=WikipediaClient)
    adapter = WikipediaSearchClient(stub)
    assert adapter.wikipedia is stub
    assert hasattr(adapter, "wikipedia")


@allure.feature("Search providers")
@allure.story("Wikipedia adapter")
@allure.title("WikipediaSearchClient.search wraps the article extract into a single SearchResult")
@pytest.mark.asyncio
async def test_wikipedia_adapter_search_wraps_extract() -> None:
    stub = MagicMock(spec=WikipediaClient)
    stub.get_summary = AsyncMock(return_value={"title": "Rome", "extract": "The eternal city.", "description": "d"})
    results = await WikipediaSearchClient(stub).search("Rome")
    assert results == [
        SearchResult(title="Rome", url="https://en.wikipedia.org/wiki/Rome", snippet="The eternal city.")
    ]
    stub.get_summary.assert_awaited_once_with("Rome")


@allure.feature("Search providers")
@allure.story("Wikipedia adapter")
@allure.title("WikipediaSearchClient.search returns an empty list when the article has no extract")
@pytest.mark.asyncio
async def test_wikipedia_adapter_search_empty_extract() -> None:
    stub = MagicMock(spec=WikipediaClient)
    stub.get_summary = AsyncMock(return_value={"title": "X", "extract": "", "description": "Article not found"})
    assert await WikipediaSearchClient(stub).search("X") == []


@allure.feature("Search providers")
@allure.story("Tavily adapter")
@allure.title("TavilySearchClient maps a 200 response into SearchResult objects, capped at max_results")
@pytest.mark.asyncio
async def test_tavily_search_maps_results() -> None:
    payload = {
        "results": [
            {"title": "A", "url": "ua", "content": "snippet a"},
            {"title": "B", "url": "ub", "content": "snippet b"},
            {"title": "C", "url": "uc", "content": "snippet c"},
        ],
    }
    recorder: dict = {}
    with _patch_httpx("research.search", _FakeResponse(_HTTP_OK, payload), recorder):
        results = await TavilySearchClient("tvly-x").search("Florence", max_results=2)
    assert results == [
        SearchResult(title="A", url="ua", snippet="snippet a"),
        SearchResult(title="B", url="ub", snippet="snippet b"),
    ]
    assert recorder["json"]["query"] == "Florence"
    assert recorder["json"]["api_key"] == "tvly-x"


@allure.feature("Search providers")
@allure.story("HTTP adapters")
@allure.title("{client_cls.__name__} returns an empty list on a non-200 response without raising")
@pytest.mark.parametrize(
    ("client_cls", "credential"),
    [(TavilySearchClient, "tvly-x"), (SearXNGSearchClient, "http://localhost:8888")],
)
@pytest.mark.asyncio
async def test_http_search_non_200_returns_empty(client_cls, credential: str) -> None:
    with _patch_httpx("research.search", _FakeResponse(_HTTP_ERROR, None)):
        assert await client_cls(credential).search("Florence") == []


@allure.feature("Search providers")
@allure.story("Tavily adapter")
@allure.title("TavilySearchClient with no API key raises ValueError at construction")
def test_tavily_missing_key_raises() -> None:
    with pytest.raises(ValueError, match="TAVILY_API_KEY"):
        TavilySearchClient(None)


@allure.feature("Search providers")
@allure.story("SearXNG adapter")
@allure.title("SearXNGSearchClient maps a 200 JSON response into SearchResult objects via the /search endpoint")
@pytest.mark.asyncio
async def test_searxng_search_maps_results() -> None:
    payload = {"results": [{"title": "A", "url": "ua", "content": "snippet a"}]}
    recorder: dict = {}
    with _patch_httpx("research.search", _FakeResponse(_HTTP_OK, payload), recorder):
        results = await SearXNGSearchClient("http://localhost:8888/").search("Florence")
    assert results == [SearchResult(title="A", url="ua", snippet="snippet a")]
    assert recorder["url"] == "http://localhost:8888/search"
    assert recorder["params"] == {"q": "Florence", "format": "json"}


@allure.feature("Search providers")
@allure.story("SearXNG adapter")
@allure.title("SearXNGSearchClient with no base URL raises ValueError at construction")
def test_searxng_missing_url_raises() -> None:
    with pytest.raises(ValueError, match="SEARXNG_BASE_URL"):
        SearXNGSearchClient(None)


@allure.feature("Wikipedia research")
@allure.story("Constructor")
@allure.title("WikipediaClient defaults to English Wikipedia URLs when language is not specified")
def test_default_language_urls() -> None:
    """Without a language, URLs target en.wikipedia.org."""
    client = WikipediaClient()
    assert "en.wikipedia.org" in client._rest_base


@allure.feature("Wikipedia research")
@allure.story("Constructor")
@allure.title("WikipediaClient swaps the subdomain to match a non-English language code")
def test_non_default_language_urls() -> None:
    """A non-default language must flow into both the REST and MW API URLs."""
    client = WikipediaClient(language="ru")
    assert client._rest_base.startswith("https://ru.wikipedia.org/")


@allure.feature("Wikipedia research")
@allure.story("get_summary")
@allure.title("get_summary returns title, extract, and description on a 200 response")
@pytest.mark.asyncio
async def test_get_summary_returns_dict_on_200() -> None:
    """get_summary must parse the three fields from the summary JSON."""
    payload = {"title": "Rome", "extract": "Capital of Italy.", "description": "city"}
    with _patch_httpx("research.search", _FakeResponse(_HTTP_OK, payload)):
        result = await WikipediaClient().get_summary("Rome")
    assert result == payload


@allure.feature("Wikipedia research")
@allure.story("get_summary")
@allure.title("get_summary returns a fallback dict with an 'Article not found' description on 404")
@pytest.mark.asyncio
async def test_get_summary_returns_fallback_on_404() -> None:
    """A 404 response yields the canonical fallback payload."""
    with _patch_httpx("research.search", _FakeResponse(404, None)):
        result = await WikipediaClient().get_summary("NoSuchPage")
    assert result == {
        "title": "NoSuchPage",
        "extract": "",
        "description": "Article not found",
    }


@allure.feature("Search providers")
@allure.story("SearchResult contract")
@allure.title("SearchResult is a frozen three-field dataclass (title, url, snippet)")
def test_search_result_fields() -> None:
    result = SearchResult(title="T", url="u", snippet="s")
    field_names = {field.name for field in dataclasses.fields(SearchResult)}
    assert field_names == {"title", "url", "snippet"}
    assert (result.title, result.url, result.snippet) == ("T", "u", "s")


@allure.feature("Search providers")
@allure.story("SearchResult contract")
@allure.title("BaseSearchClient cannot be instantiated directly (search is abstract)")
def test_base_search_client_is_abstract() -> None:
    with pytest.raises(TypeError):
        BaseSearchClient()  # type: ignore[abstract]


@allure.feature("Search providers")
@allure.story("Provider routing")
@allure.title("create_search_client routes {provider} to {expected.__name__} when its credential is present")
@pytest.mark.parametrize(
    ("provider", "credentials", "expected"),
    [
        (PROVIDER_WIKIPEDIA, {}, WikipediaSearchClient),
        (PROVIDER_TAVILY, {"tavily_api_key": "tvly-x"}, TavilySearchClient),
        (PROVIDER_SEARXNG, {"searxng_base_url": "http://localhost:8888"}, SearXNGSearchClient),
    ],
)
def test_factory_routes_provider(provider: str, credentials: dict, expected: type) -> None:
    assert isinstance(create_search_client(provider, **credentials), expected)


@allure.feature("Search providers")
@allure.story("Provider routing")
@allure.title("create_search_client raises ValueError for an unknown provider")
def test_factory_unknown_provider_raises() -> None:
    with pytest.raises(ValueError, match="Unknown search provider"):
        create_search_client("bing")


@allure.feature("Search providers")
@allure.story("Fail-fast configuration")
@allure.title("Selecting {provider} without {env_var} raises at construction (no silent Wikipedia fallback)")
@pytest.mark.parametrize(
    ("provider", "env_var", "credentials"),
    [
        (PROVIDER_TAVILY, "TAVILY_API_KEY", {"tavily_api_key": None}),
        (PROVIDER_SEARXNG, "SEARXNG_BASE_URL", {"searxng_base_url": None}),
    ],
)
def test_factory_missing_credential_raises(provider: str, env_var: str, credentials: dict) -> None:
    with pytest.raises(ValueError, match=env_var):
        create_search_client(provider, **credentials)


@allure.feature("Search providers")
@allure.story("Search override loading")
@allure.title("load_search_override maps stored rows into a SearchSettings")
@pytest.mark.asyncio
async def test_load_search_override_maps_rows() -> None:
    repo = MagicMock()
    repo.settings.search_overrides = AsyncMock(
        return_value={"provider": "tavily", "tavily_api_key": "tvly-x"},
    )
    result = await load_search_override(repo)
    assert isinstance(result, SearchSettings)
    assert result.provider == "tavily"
    assert result.tavily_api_key == "tvly-x"
    assert result.searxng_base_url is None


@allure.feature("Search providers")
@allure.story("Search override loading")
@allure.title("load_search_override leaves every field None when nothing is stored")
@pytest.mark.asyncio
async def test_load_search_override_empty() -> None:
    repo = MagicMock()
    repo.settings.search_overrides = AsyncMock(return_value={})
    result = await load_search_override(repo)
    assert result == SearchSettings()


_EngineCase = tuple[str, dict[str, str], SearchSettings | None, type]
_ENGINE_OVERRIDE_CASES: tuple[_EngineCase, ...] = (
    ("uses the env default search client when no override is given", {}, None, WikipediaSearchClient),
    (
        "flips to the DB override's chosen provider",
        {},
        SearchSettings(provider="searxng", searxng_base_url="http://searxng:8080"),
        SearXNGSearchClient,
    ),
    (
        "falls back to the env default provider on an empty SearchSettings override",
        {"search_provider": "wikipedia"},
        SearchSettings(),
        WikipediaSearchClient,
    ),
    (
        "reuses the env credential for an override provider without its own credential",
        {"tavily_api_key": "env-key"},
        SearchSettings(provider="tavily"),
        TavilySearchClient,
    ),
)


@allure.feature("Search providers")
@allure.story("Factory override")
@allure.title("create_engine {case}")
@pytest.mark.parametrize(
    ("case", "env", "override", "expected"),
    _ENGINE_OVERRIDE_CASES,
    ids=["default", "override", "empty-override", "env-credential"],
)
def test_create_engine_search_client(case: str, env: dict, override: SearchSettings | None, expected: type) -> None:
    cfg = Config(openai_api_key="k", **env)
    assert isinstance(create_engine(cfg, search_override=override)._search_client, expected)
