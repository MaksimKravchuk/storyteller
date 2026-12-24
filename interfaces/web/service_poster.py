"""Paint an optional illustration onto a story's library playbill (ADR-0020).

Every story has a free, deterministic playbill (:mod:`interfaces.web.playbill`). An illustration is a
paid image call: only on request, once per story, ``poster_daily_image_quota`` times per player per
rolling day, after the beta kill switch, budget check and moderation.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from loguru import logger

from config import Config
from db.repo_web_games import PosterImage
from db.repository import GameRepository
from engine.moderation import moderate_input
from interfaces.web import beta_policy, errors
from interfaces.web.service import owned_session_context
from interfaces.web.view_schemas import Playbill
from llm.image_client import GeneratedImage, ImageClient, OpenAIImageClient
from safety.moderator import build_moderator

POSTER_AGENT = "PosterIllustrator"


def posters_available(cfg: Config) -> bool:
    """Return whether players may request poster illustrations."""
    return cfg.poster_images_enabled and bool(cfg.openai_api_key)


def default_image_client(cfg: Config) -> ImageClient:
    """Build the configured OpenAI image client."""
    return OpenAIImageClient(
        api_key=cfg.openai_api_key or "",
        model=cfg.poster_image_model,
        quality=cfg.poster_image_quality,
    )


def poster_prompt(playbill: Playbill) -> str:
    """Compose the illustration prompt from the playbill.

    Cast names are deliberately left out: the picture shows the hero and the
    place, and the typography (title, tagline, cast) is drawn by the client.
    """
    place = playbill.place or playbill.region
    hero = playbill.hero_look or "a lone traveller"
    return (
        "Illustrated vintage theatre poster for an interactive story. "
        f"Setting: {playbill.setting} ({playbill.era}, {playbill.region}). Scene: {place}, {playbill.daypart}. "
        f"Hero: {hero}. Mood: {playbill.tagline} "
        "Painterly, dramatic stage lighting, rich deep colours, portrait composition, "
        "the hero small against the place. No text, no letters, no captions, no logos."
    )


def cost_log_entry(session_id: str, prompt: str, image: GeneratedImage) -> dict[str, object]:
    """Describe one illustration as an ``ai_call_logs`` row for spend reports and quotas."""
    return {
        "session_id": session_id,
        "agent_name": POSTER_AGENT,
        "model": image.model,
        "system_prompt": "",
        "messages": [{"role": "user", "content": prompt}],
        "response_content": f"[{image.mime} image, {len(image.image_bytes)} bytes]",
        "prompt_tokens": image.input_tokens,
        "completion_tokens": image.output_tokens,
        "duration_ms": image.duration_ms,
    }


async def _prepare(repo: GameRepository, cfg: Config, player_id: str, game_id: str) -> tuple[str, str]:
    """Run every check that must pass before paying for an image; return (session_id, prompt)."""
    await beta_policy.BetaPolicy(repo, cfg).ensure_open()
    session_id, _ = await owned_session_context(repo, player_id, game_id)
    stored = await repo.web_games.posters.get_playbill(session_id)
    if stored is None:
        raise errors.PosterMissingError()
    raw_playbill, has_image = stored
    if has_image:
        raise errors.PosterExistsError()
    prompt = poster_prompt(Playbill.model_validate(raw_playbill))
    since = datetime.now(UTC) - timedelta(days=1)
    if await repo.web_games.posters.painted_since(player_id, since) >= cfg.poster_daily_image_quota:
        raise errors.PosterQuotaError()
    await moderate_input(build_moderator(cfg), prompt)
    return session_id, prompt


async def illustrate_poster(repo: GameRepository, cfg: Config, player_id: str, game_id: str) -> None:
    """Generate, cost-log, and store one illustration for an owned story."""
    if not posters_available(cfg):
        raise errors.PosterUnavailableError()
    # Painting takes tens of seconds; its own lock keeps the player's turns and game starts
    # (which hold ``player_lock(player_id)``) from waiting on it.
    async with beta_policy.player_lock(f"poster:{player_id}"):
        session_id, prompt = await _prepare(repo, cfg, player_id, game_id)
        client = default_image_client(cfg)
        try:
            image = await client.generate(prompt)
        except Exception as exc:
            logger.exception("Poster illustration failed at the image provider")
            raise errors.PosterFailedError("image provider failed") from exc
        # The paid image's cost is committed before storing it can refuse or fail.
        await repo.ai_logs.save([cost_log_entry(session_id, prompt, image)], user_id=player_id)
        await repo.commit()
        if not await repo.web_games.posters.save_image(
            session_id, PosterImage(image_bytes=image.image_bytes, mime=image.mime)
        ):
            raise errors.PosterExistsError()
        await repo.commit()
