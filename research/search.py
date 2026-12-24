"""Search clients for world research: Wikipedia (default), Tavily and self-hosted SearXNG (ADR-0007)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import httpx

PROVIDER_WIKIPEDIA = "wikipedia"
PROVIDER_TAVILY = "tavily"
PROVIDER_SEARXNG = "searxng"

_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str


class BaseSearchClient(ABC):
    @abstractmethod
    async def search(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        """Return up to ``max_results`` results; a missing article, HTTP error or zero hits yield ``[]``."""


def _to_result(hit: dict[str, Any]) -> SearchResult:
    return SearchResult(title=hit.get("title", ""), url=hit.get("url", ""), snippet=hit.get("content", ""))


class WikipediaClient:
    """Async client for the Wikipedia REST API."""

    def __init__(self, language: str = "en") -> None:
        self._rest_base = f"https://{language}.wikipedia.org/api/rest_v1"

    async def get_summary(self, title: str) -> dict[str, str]:
        """Return the article's ``title``, ``extract`` and ``description``; a failed request yields an empty extract."""
        url = f"{self._rest_base}/page/summary/{title}"
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            resp = await client.get(url)
        if resp.status_code != 200:
            return {"title": title, "extract": "", "description": "Article not found"}
        summary = resp.json()
        return {
            "title": summary.get("title", title),
            "extract": summary.get("extract", ""),
            "description": summary.get("description", ""),
        }


class WikipediaSearchClient(BaseSearchClient):
    """Looks the query up as an article title and returns its extract as the single result.

    The Data Miner reads :attr:`wikipedia` directly for its fact lookups on this backend.
    """

    def __init__(self, wikipedia_client: WikipediaClient | None = None) -> None:
        self.wikipedia = wikipedia_client or WikipediaClient()

    async def search(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        summary = await self.wikipedia.get_summary(query)
        if not summary["extract"]:
            return []
        title = summary["title"]
        page_url = f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}"
        return [SearchResult(title=title, url=page_url, snippet=summary["extract"])]


class TavilySearchClient(BaseSearchClient):
    """Queries the hosted Tavily API with raw ``httpx``, so no SDK dependency."""

    def __init__(self, api_key: str | None) -> None:
        if not api_key:
            raise ValueError("Tavily search requires TAVILY_API_KEY")
        self._api_key = api_key

    async def search(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        payload = {"api_key": self._api_key, "query": query, "max_results": max_results}
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            response = await client.post("https://api.tavily.com/search", json=payload)
        if response.status_code != 200:
            return []
        hits = response.json().get("results", [])
        return [_to_result(hit) for hit in hits[:max_results]]


class SearXNGSearchClient(BaseSearchClient):
    """Queries a self-hosted SearXNG instance's JSON API."""

    def __init__(self, base_url: str | None) -> None:
        if not base_url:
            raise ValueError("SearXNG search requires SEARXNG_BASE_URL")
        self._search_url = f"{base_url.rstrip('/')}/search"

    async def search(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            response = await client.get(self._search_url, params={"q": query, "format": "json"})
        if response.status_code != 200:
            return []
        hits = response.json().get("results", [])
        return [_to_result(hit) for hit in hits[:max_results]]


def create_search_client(
    provider: str,
    *,
    tavily_api_key: str | None = None,
    searxng_base_url: str | None = None,
) -> BaseSearchClient:
    """Create the client for ``provider``.

    An unknown provider or a missing key or URL raises ``ValueError`` instead of falling back to Wikipedia.
    """
    if provider == PROVIDER_WIKIPEDIA:
        return WikipediaSearchClient()
    if provider == PROVIDER_TAVILY:
        return TavilySearchClient(tavily_api_key)
    if provider == PROVIDER_SEARXNG:
        return SearXNGSearchClient(searxng_base_url)
    raise ValueError(f"Unknown search provider: {provider}")
