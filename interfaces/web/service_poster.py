"""Paint an optional illustration onto a story's library playbill (ADR-0020).

Every story already has a free, deterministic playbill (see
:mod:`interfaces.web.playbill`). An illustration is a paid image-model call,
so it only runs when the player asks and the operator has enabled it: at
most once per story and ``poster_daily_image_quota`` times per player per
rolling day, after the beta kill switch/budget check and moderation.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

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
_QUOTA_WINDOW = timedelta(days=1)
# Painting takes tens of seconds; it gets its own lock so the player's turns
# and game starts (which hold ``player_lock(player_id)``) never wait on it.
_POSTER_LOCK_PREFIX = "poster:"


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
        "Setting: {0} ({1}, {2}). Scene: {3}, {4}. Hero: {5}. Mood: {6} "
        "Painterly, dramatic stage lighting, rich deep colours, portrait composition, "
        "the hero small against the place. No text, no letters, no captions, no logos."
    ).format(playbill.setting, playbill.era, playbill.region, place, playbill.daypart, hero, playbill.tagline)


def cost_log_entry(session_id: str, prompt: str, image: GeneratedImage) -> dict[str, object]:
    """Describe one illustration as an ``ai_call_logs`` row for spend reports and quotas."""
    return {
        "session_id": session_id,
        "agent_name": POSTER_AGENT,
        "model": image.model,
        "system_prompt": "",
        "messages": [{"role": "user", "content": prompt}],
        "response_content": "[{0} image, {1} bytes]".format(image.mime, len(image.image_bytes)),
        "prompt_tokens": image.input_tokens,
        "completion_tokens": image.output_tokens,
        "duration_ms": image.duration_ms,
    }


async def paint(client: ImageClient, prompt: str) -> GeneratedImage:
    """Generate the illustration, turning any provider failure into ``PosterFailedError``."""
    try:
        return await client.generate(prompt)
    except Exception as exc:
        logger.exception("Poster illustration failed at the image provider")
        raise errors.PosterFailedError("image provider failed") from exc


async def _ensure_daily_quota(repo: GameRepository, cfg: Config, player_id: str) -> None:
    since = datetime.now(timezone.utc) - _QUOTA_WINDOW
    if await repo.web_games.posters.painted_since(player_id, since) >= cfg.poster_daily_image_quota:
        raise errors.PosterQuotaError()


async def _load_playbill(repo: GameRepository, session_id: str) -> Playbill:
    stored = await repo.web_games.posters.get_playbill(session_id)
    if stored is None:
        raise errors.PosterMissingError()
    raw_playbill, has_image = stored
    if has_image:
        raise errors.PosterExistsError()
    return Playbill.model_validate(raw_playbill)


async def _prepare(repo: GameRepository, cfg: Config, player_id: str, game_id: str) -> tuple[str, str]:
    """Run every check that must pass before paying for an image; return (session_id, prompt)."""
    await beta_policy.BetaPolicy(repo, cfg).ensure_open()
    session_id, _ = await owned_session_context(repo, player_id, game_id)
    prompt = poster_prompt(await _load_playbill(repo, session_id))
    await _ensure_daily_quota(repo, cfg, player_id)
    await moderate_input(build_moderator(cfg), prompt)
    return session_id, prompt


async def _commit_cost(
    repo: GameRepository,
    player_id: str,
    session_id: str,
    prompt: str,
    image: GeneratedImage,
) -> None:
    """Commit a paid image's cost row before storing it can refuse or fail."""
    cost_row = cost_log_entry(session_id, prompt, image)
    await repo.ai_logs.save([cost_row], user_id=player_id)
    await repo.commit()


async def illustrate_poster(repo: GameRepository, cfg: Config, player_id: str, game_id: str) -> None:
    """Generate, cost-log, and store one illustration for an owned story."""
    if not posters_available(cfg):
        raise errors.PosterUnavailableError()
    async with beta_policy.player_lock(_POSTER_LOCK_PREFIX + player_id):
        session_id, prompt = await _prepare(repo, cfg, player_id, game_id)
        image = await paint(default_image_client(cfg), prompt)
        await _commit_cost(repo, player_id, session_id, prompt, image)
        stored = PosterImage(image_bytes=image.image_bytes, mime=image.mime)
        if not await repo.web_games.posters.save_image(session_id, stored):
            raise errors.PosterExistsError()
        await repo.commit()
