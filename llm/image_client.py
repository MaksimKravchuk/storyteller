"""Image generation for optional story-poster illustrations (ADR-0020).

Kept apart from the chat-completion clients: posters are the only image
call, they are paid per image, and they only run on an explicit player
request. The OpenAI SDK is imported lazily like ``llm.openai_client``.
"""

from __future__ import annotations

import base64
import time
from dataclasses import dataclass
from typing import Final, Literal, Protocol, cast

_POSTER_SIZE: Final = "1024x1536"
_OUTPUT_FORMAT: Final = "webp"
_ImageQuality = Literal["low", "medium", "high", "auto"]
_OUTPUT_COMPRESSION = 82
# Image generation is slow, but the SDK default of 600 s per attempt is not a useful bound.
_REQUEST_TIMEOUT_S = 180


@dataclass(frozen=True)
class GeneratedImage:
    """One generated image plus the usage needed for cost telemetry."""

    image_bytes: bytes
    mime: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    duration_ms: int


class ImageClient(Protocol):
    """Anything that turns a prompt into a :class:`GeneratedImage`."""

    async def generate(self, prompt: str) -> GeneratedImage:
        """Generate one portrait poster image for ``prompt``."""
        ...


class OpenAIImageClient:
    """Portrait poster images from an OpenAI ``gpt-image`` model."""

    def __init__(self, api_key: str, model: str, quality: str) -> None:
        from openai import AsyncOpenAI

        self._client = AsyncOpenAI(api_key=api_key, timeout=_REQUEST_TIMEOUT_S)
        self._model = model
        self._quality = quality

    async def generate(self, prompt: str) -> GeneratedImage:
        """Generate one portrait WebP poster for ``prompt``."""
        started = time.monotonic()
        response = await self._client.images.generate(
            model=self._model,
            prompt=prompt,
            size=_POSTER_SIZE,
            quality=cast(_ImageQuality, self._quality),  # config str; the API rejects unknown values
            output_format=_OUTPUT_FORMAT,
            output_compression=_OUTPUT_COMPRESSION,
            n=1,
        )
        encoded = response.data[0].b64_json if response.data else None
        if not encoded:
            raise ValueError("image model returned no image data")
        return GeneratedImage(
            image_bytes=base64.b64decode(encoded),
            mime="image/webp",
            model=self._model,
            input_tokens=response.usage.input_tokens if response.usage else None,
            output_tokens=response.usage.output_tokens if response.usage else None,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
