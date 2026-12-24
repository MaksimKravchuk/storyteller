"""Every provider SDK client is built with a bounded timeout.

SDK defaults are a 600 s read timeout with 2 retries; layered under the
app's own retries one hung upstream call could hold a turn (and the
player's lock) for over an hour.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import allure
import httpx
import pytest
from openai import RateLimitError

from llm.image_client import OpenAIImageClient
from llm.retry import call_with_retry
from safety.openai_provider import OpenAIModerationProvider

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("LLM clients"),
    allure.story("Timeouts and retries"),
]


@allure.title("Image and moderation clients carry bounded timeouts")
def test_other_client_timeouts() -> None:
    assert OpenAIImageClient(api_key="k", model="gpt-image", quality="low")._client.timeout == 180
    assert OpenAIModerationProvider(api_key="k")._get_client().timeout == 15


@allure.title("A 429 with Retry-After waits the server-directed cooldown (capped at 60 s) before retrying")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("headers", "expected_delay"), [({"retry-after": "10"}, 10), ({"retry-after-ms": "900000"}, 60)]
)
async def test_app_retry_honors_retry_after(headers: dict[str, str], expected_delay: float) -> None:
    request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    response = httpx.Response(429, request=request, headers=headers)
    create = AsyncMock(side_effect=[RateLimitError("slow down", response=response, body=None), "ok"])
    sleep = AsyncMock()
    with patch("llm.retry.asyncio.sleep", new=sleep):
        assert await call_with_retry(create, (RateLimitError,), "openai_client") == "ok"
    sleep.assert_awaited_once_with(expected_delay)
