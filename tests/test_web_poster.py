"""Tests for on-demand poster illustrations: prompt and service guards."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import allure
import pytest
from fastapi.testclient import TestClient

from db.repo_web_games import PosterImage
from interfaces.web import deps, errors, service_poster
from interfaces.web.app import app
from safety.moderator import SafetyRejectedError
from tests._poster_helpers import (
    PLAYER,
    WEBP,
    fake_cfg,
    fake_painter,
    fake_repo,
    illustrate,
    playbill,
    stored_playbill,
)

pytestmark = [
    allure.epic("Player Interfaces"),
    allure.feature("Web UI"),
]

_STORY = "Story posters"


@allure.story(_STORY)
@allure.title("poster_prompt paints the hero and place but never names the cast")
def test_prompt_uses_hero_and_place_not_cast() -> None:
    prompt = service_poster.poster_prompt(playbill())

    assert "a lean scribe with inky fingers" in prompt
    assert "Forum Romanum" in prompt
    assert "Rome, the Ides of March" in prompt
    assert "Marcus" not in prompt
    assert "No text" in prompt


@allure.story(_STORY)
@allure.title("posters_available needs both the operator flag and an OpenAI key")
@pytest.mark.parametrize(
    ("enabled", "api_key", "expected"),
    [(True, "sk-test", True), (False, "sk-test", False), (True, None, False), (True, "", False)],
)
def test_posters_available(enabled: bool, api_key: str | None, expected: bool) -> None:
    assert service_poster.posters_available(fake_cfg(enabled=enabled, api_key=api_key)) is expected


@pytest.mark.asyncio
@allure.story(_STORY)
@allure.title("illustrate_poster stores the image, logs its cost as a PosterIllustrator call, and commits")
async def test_illustrate_stores_logs_and_commits() -> None:
    repo, client = fake_repo(), fake_painter()

    await illustrate(repo, fake_cfg(), client)

    save_image = repo.web_games.posters.save_image
    save_image.assert_awaited_once_with("sess-1", PosterImage(image_bytes=b"RIFF-webp", mime=WEBP))
    log_call = repo.ai_logs.save.await_args
    logged_rows = log_call.args[0]
    assert log_call.kwargs == {"user_id": PLAYER}
    assert logged_rows[0]["agent_name"] == "PosterIllustrator"
    assert (logged_rows[0]["prompt_tokens"], logged_rows[0]["completion_tokens"]) == (120, 4160)
    assert logged_rows[0]["model"] == "gpt-image-1-mini"
    assert repo.commit.await_count == 2
    assert "Forum Romanum" in client.generate.await_args.args[0]


@pytest.mark.asyncio
@allure.story(_STORY)
@allure.title("illustrate_poster counts this player's paintings over the last day")
async def test_illustrate_counts_recent_paintings() -> None:
    repo = fake_repo()

    await illustrate(repo, fake_cfg(), fake_painter())

    painted_since = repo.web_games.posters.painted_since
    player_id, since = painted_since.await_args.args
    assert player_id == PLAYER
    assert isinstance(since, datetime)


@pytest.mark.asyncio
@allure.story(_STORY)
@allure.title("illustrate_poster paints under a poster-only lock so turns never wait on it")
async def test_illustrate_uses_poster_lock() -> None:
    lock = MagicMock()

    with patch.object(service_poster.beta_policy, "player_lock", new=lock):
        await illustrate(fake_repo(), fake_cfg(), fake_painter())

    lock.assert_called_once_with("poster:{0}".format(PLAYER))


@pytest.mark.asyncio
@allure.story(_STORY)
@allure.title("illustrate_poster refuses before any paid call when illustrations are unavailable")
@pytest.mark.parametrize(("enabled", "api_key"), [(False, "sk-test"), (True, None)])
async def test_illustrate_unavailable(enabled: bool, api_key: str | None) -> None:
    client = fake_painter()

    with pytest.raises(errors.PosterUnavailableError):
        await illustrate(fake_repo(), fake_cfg(enabled=enabled, api_key=api_key), client)

    client.generate.assert_not_awaited()


@pytest.mark.asyncio
@allure.story(_STORY)
@allure.title("illustrate_poster hides stories the player does not own")
async def test_illustrate_not_owned() -> None:
    client = fake_painter()

    with pytest.raises(errors.GameNotFoundError):
        await illustrate(fake_repo(owned=False), fake_cfg(), client)

    client.generate.assert_not_awaited()


@pytest.mark.asyncio
@allure.story(_STORY)
@allure.title("illustrate_poster refuses stories without a playbill or with an illustration already")
@pytest.mark.parametrize(
    ("stored", "error"),
    [(None, errors.PosterMissingError), (stored_playbill(has_image=True), errors.PosterExistsError)],
)
async def test_illustrate_needs_bare_playbill(stored: tuple[dict, bool] | None, error: type[Exception]) -> None:
    client = fake_painter()

    with pytest.raises(error):
        await illustrate(fake_repo(stored=stored), fake_cfg(), client)

    client.generate.assert_not_awaited()


@pytest.mark.asyncio
@allure.story(_STORY)
@allure.title("illustrate_poster stops at the daily quota before paying for an image")
async def test_illustrate_quota_reached() -> None:
    client = fake_painter()

    with pytest.raises(errors.PosterQuotaError):
        await illustrate(fake_repo(painted_today=3), fake_cfg(quota=3), client)

    client.generate.assert_not_awaited()


@pytest.mark.asyncio
@allure.story(_STORY)
@allure.title("illustrate_poster refuses a flagged prompt through the shared moderation path")
async def test_illustrate_moderation_flagged() -> None:
    client = fake_painter()
    moderator = MagicMock()
    moderator.check = AsyncMock(return_value=MagicMock(flagged=True))
    moderator.refusal_message = MagicMock(return_value="Let's keep the poster within the story's limits.")

    with pytest.raises(SafetyRejectedError, match="within the story's limits"):
        await illustrate(fake_repo(), fake_cfg(), client, moderator=moderator)

    client.generate.assert_not_awaited()


@pytest.mark.asyncio
@allure.story(_STORY)
@allure.title("illustrate_poster reports a provider failure without storing, logging, or committing")
async def test_illustrate_provider_failure() -> None:
    repo = fake_repo()

    with pytest.raises(errors.PosterFailedError):
        await illustrate(repo, fake_cfg(), fake_painter(RuntimeError("provider down")))

    save_image = repo.web_games.posters.save_image
    save_image.assert_not_awaited()
    repo.ai_logs.save.assert_not_awaited()
    repo.commit.assert_not_awaited()


@pytest.mark.asyncio
@allure.story(_STORY)
@allure.title("illustrate_poster keeps the first illustration but still logs the cost of an unstored one")
async def test_illustrate_unstored_image_is_still_cost_logged() -> None:
    repo = fake_repo()
    repo.web_games.posters.save_image = AsyncMock(return_value=False)

    with pytest.raises(errors.PosterExistsError):
        await illustrate(repo, fake_cfg(), fake_painter())

    log_call = repo.ai_logs.save.await_args
    assert log_call.args[0][0]["agent_name"] == "PosterIllustrator"
    repo.commit.assert_awaited_once_with()


@pytest.mark.asyncio
@allure.story(_STORY)
@allure.title("illustrate_poster commits the paid image's cost before a storage failure can lose it")
async def test_illustrate_commits_cost_before_storing() -> None:
    repo = fake_repo()
    repo.web_games.posters.save_image = AsyncMock(side_effect=RuntimeError("db down"))

    with pytest.raises(RuntimeError, match="db down"):
        await illustrate(repo, fake_cfg(), fake_painter())

    repo.ai_logs.save.assert_awaited_once()
    repo.commit.assert_awaited_once_with()


@pytest.fixture
def poster_client() -> Iterator[TestClient]:
    cfg, repo = fake_cfg(), fake_repo()
    app.dependency_overrides[deps.get_cfg] = lambda: cfg
    app.dependency_overrides[deps.get_repo] = lambda: repo
    app.dependency_overrides[deps.get_beta_player_id] = lambda: PLAYER
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@allure.story(_STORY)
@allure.title("POST /api/games/{id}/poster returns 201 once the illustration is stored")
def test_route_paint_created(poster_client: TestClient) -> None:
    with patch.object(service_poster, "illustrate_poster", new=AsyncMock()):
        response = poster_client.post("/api/games/game-1/poster")

    assert response.status_code == 201
    assert response.json() == {"has_poster_image": True}


@allure.story(_STORY)
@allure.title("POST /api/games/{id}/poster maps each refusal to a player-safe status")
@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (errors.PosterUnavailableError("off"), 404),
        (errors.PosterMissingError("s"), 404),
        (errors.GameNotFoundError(PLAYER), 404),
        (errors.PosterExistsError("s"), 409),
        (errors.PosterQuotaError("q"), 429),
        (SafetyRejectedError("Not that.", MagicMock()), 400),
        (errors.PosterFailedError("down"), 503),
        (service_poster.beta_policy.BetaAccessDeniedError("Paused.", reason="beta_disabled"), 503),
        (service_poster.beta_policy.BetaAccessDeniedError("Limit.", reason="daily_turn_quota"), 429),
    ],
)
def test_route_paint_errors(poster_client: TestClient, error: Exception, status_code: int) -> None:
    with patch.object(service_poster, "illustrate_poster", new=AsyncMock(side_effect=error)):
        response = poster_client.post("/api/games/game-1/poster")

    assert response.status_code == status_code
    assert "Traceback" not in response.text


@allure.story(_STORY)
@allure.title("GET /api/games/{id}/poster serves the stored image as an immutable private resource")
def test_route_get_image(poster_client: TestClient) -> None:
    response = poster_client.get("/api/games/game-1/poster")

    assert response.status_code == 200
    assert response.headers["content-type"] == WEBP
    assert response.content == b"RIFF-webp"
    assert response.headers["cache-control"] == "private, max-age=31536000, immutable"


@allure.story(_STORY)
@allure.title("GET /api/games/{id}/poster is 404 when the player's story has no illustration")
def test_route_get_image_missing(poster_client: TestClient) -> None:
    repo = app.dependency_overrides[deps.get_repo]()
    repo.web_games.posters.get_image_for_player = AsyncMock(return_value=None)

    response = poster_client.get("/api/games/game-1/poster")

    assert response.status_code == 404
    repo.web_games.posters.get_image_for_player.assert_awaited_once_with(PLAYER, "game-1")
