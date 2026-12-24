"""Provider-agnostic search abstraction for the Data Miner.

Mirrors the LLM provider pattern (``llm/base_client.py`` + ``llm/factory.py``):
a small typed result, an abstract async client, concrete Wikipedia / Tavily /
SearXNG implementations and a factory that maps a provider name to one of
them. The Data Miner researches a game setting through this interface, so the
backing search engine is swappable via configuration without touching the
agent.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import httpx

PROVIDER_WIKIPEDIA = "wikipedia"
PROVIDER_TAVILY = "tavily"
PROVIDER_SEARXNG = "searxng"

_TAVILY_URL = "https://api.tavily.com/search"
_WIKI_URL = "https://en.wikipedia.org/wiki/{0}"
_TIMEOUT_SECONDS = 10.0
_HTTP_OK = 200
_KEY_EXTRACT = "extract"
_KEY_TITLE = "title"


@dataclass(frozen=True)
class SearchResult:
    """A single research hit returned by a :class:`BaseSearchClient`."""

    title: str
    url: str
    snippet: str


class BaseSearchClient(ABC):
    """Provider-agnostic research search interface."""

    @abstractmethod
    async def search(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        """Return up to ``max_results`` results for ``query``.

        Implementations degrade to an empty list on a missing article,
        a non-success HTTP status, or zero hits — they do not raise for
        the "no results" case, so callers can treat an empty list as a
        soft miss.
        """


def _to_result(hit: dict[str, Any]) -> SearchResult:
    return SearchResult(
        title=hit.get(_KEY_TITLE, ""),
        url=hit.get("url", ""),
        snippet=hit.get("content", ""),
    )


class WikipediaClient:
    """Lightweight async client for the Wikipedia REST API.

    Used by the Data Miner to ground game settings in real historical data.
    """

    def __init__(self, language: str = "en") -> None:
        self._rest_base = f"https://{language}.wikipedia.org/api/rest_v1"

    async def get_summary(self, title: str) -> dict[str, str]:
        """Fetch the summary (extract + description) for an article.

        Returns ``{"title": str, "extract": str, "description": str}``.
        """
        url = f"{self._rest_base}/page/summary/{title}"
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            resp = await client.get(url)
        if resp.status_code == _HTTP_OK:
            summary_json = resp.json()
            return {
                _KEY_TITLE: summary_json.get(_KEY_TITLE, title),
                _KEY_EXTRACT: summary_json.get(_KEY_EXTRACT, ""),
                "description": summary_json.get("description", ""),
            }
        return {
            _KEY_TITLE: title,
            _KEY_EXTRACT: "",
            "description": "Article not found",
        }


class WikipediaSearchClient(BaseSearchClient):
    """Adapts the existing :class:`WikipediaClient` to the search interface.

    ``search`` looks the query up as an article title and returns a single
    result whose ``snippet`` is the article extract — the encyclopedic
    summary the Data Miner has always grounded settings in. The wrapped
    client is exposed as :attr:`wikipedia` so the Data Miner keeps its
    extract-based fact lookups on the default backend, and so existing
    callers that injected a ``WikipediaClient`` keep working unchanged.
    """

    def __init__(self, wikipedia_client: WikipediaClient | None = None) -> None:
        self.wikipedia = wikipedia_client or WikipediaClient()

    async def search(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        """Return the Wikipedia summary for ``query`` as a single result.

        Yields an empty list when the article has no extract (e.g. a 404
        fallback), so the Data Miner treats it as a soft miss exactly as
        it did with the raw summary dict.
        """
        summary = await self.wikipedia.get_summary(query)
        extract = summary.get(_KEY_EXTRACT, "")
        if not extract:
            return []
        title = summary.get(_KEY_TITLE, query)
        page_url = _WIKI_URL.format(title.replace(" ", "_"))
        return [SearchResult(title=title, url=page_url, snippet=extract)]


class TavilySearchClient(BaseSearchClient):
    """Queries the Tavily search API (hosted AI search) via raw ``httpx``.

    Uses no Tavily SDK so the integration adds no new dependency. Requires an
    API key; a missing key raises ``ValueError`` at construction rather than
    silently falling back to another provider.
    """

    def __init__(self, api_key: str | None) -> None:
        if not api_key:
            raise ValueError("Tavily search requires TAVILY_API_KEY")
        self._api_key = api_key

    async def search(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        """POST ``query`` to Tavily and map the hits into search results."""
        payload = {"api_key": self._api_key, "query": query, "max_results": max_results}
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            response = await client.post(_TAVILY_URL, json=payload)
        if response.status_code != _HTTP_OK:
            return []
        hits = response.json().get("results", [])
        return [_to_result(hit) for hit in hits[:max_results]]


class SearXNGSearchClient(BaseSearchClient):
    """Queries a self-hosted SearXNG instance's JSON API over ``httpx``.

    Requires the instance base URL; a missing URL raises ``ValueError`` at
    construction rather than silently falling back to another provider.
    """

    def __init__(self, base_url: str | None) -> None:
        if not base_url:
            raise ValueError("SearXNG search requires SEARXNG_BASE_URL")
        self._search_url = "{}/search".format(base_url.rstrip("/"))

    async def search(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        """GET ``query`` from the SearXNG JSON API and map the hits."""
        query_params = {"q": query, "format": "json"}
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            response = await client.get(self._search_url, params=query_params)
        if response.status_code != _HTTP_OK:
            return []
        hits = response.json().get("results", [])
        return [_to_result(hit) for hit in hits[:max_results]]


def create_search_client(
    provider: str,
    *,
    tavily_api_key: str | None = None,
    searxng_base_url: str | None = None,
) -> BaseSearchClient:
    """Create the search client for ``provider``.

    ``wikipedia`` (the default) needs no configuration. ``tavily`` requires
    ``tavily_api_key`` and ``searxng`` requires ``searxng_base_url``; a missing
    value raises ``ValueError`` at construction rather than silently falling
    back to Wikipedia. An unknown provider also raises ``ValueError``.
    """
    if provider == PROVIDER_WIKIPEDIA:
        return WikipediaSearchClient()
    if provider == PROVIDER_TAVILY:
        return TavilySearchClient(tavily_api_key)
    if provider == PROVIDER_SEARXNG:
        return SearXNGSearchClient(searxng_base_url)
    raise ValueError(f"Unknown search provider: {provider}")
