"""Tests for personal-link sign-in and the account gate in the web API."""

from __future__ import annotations

from collections.abc import Iterator
from unittest import mock

import allure
import pytest
from fastapi.testclient import TestClient

from config import Config
from defaults.entitlements import USER_PLAN_ADMIN
from interfaces.web import auth, schemas, service
from interfaces.web.app import app
from interfaces.web.deps import get_cfg, get_player_id, get_repo
from interfaces.web.transcript import render_narrator_html

_HTTP_OK = 200
_HTTP_CREATED = 201
_HTTP_NO_CONTENT = 204
_HTTP_UNAUTHORIZED = 401
_HTTP_SERVICE_UNAVAILABLE = 503

_ACCOUNT_ID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
_LEGACY_PLAYER_ID = "11111111-1111-1111-1111-111111111111"
_LOGIN_KEY = "good-login-key"
_EMAIL = "friend@example.com"

pytestmark = [
    allure.epic("Player Interfaces"),
    allure.feature("Web UI Auth"),
]


async def _account_by_key(login_key: str) -> dict[str, object] | None:
    if login_key != _LOGIN_KEY:
        return None
    return {
        "id": _ACCOUNT_ID,
        "email": _EMAIL,
        "plan": "friend_beta",
        "is_admin": False,
        "mature_content": False,
    }


@pytest.fixture
def mock_repo() -> mock.MagicMock:
    repo = mock.MagicMock(name="repo")
    repo.accounts = mock.AsyncMock(name="accounts")
    repo.accounts.get_by_login_key.side_effect = _account_by_key
    return repo


@pytest.fixture
def client(mock_repo: mock.MagicMock) -> Iterator[TestClient]:
    app.dependency_overrides[get_cfg] = lambda: Config(beta_auth_required=True, poster_images_enabled=False)
    app.dependency_overrides[get_repo] = lambda: mock_repo
    app.dependency_overrides[get_player_id] = lambda: _LEGACY_PLAYER_ID
    try:
        # https: the login cookie is Secure, so a plain-http client would never send it back.
        yield TestClient(app, base_url="https://testserver")
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def start_game() -> Iterator[mock.AsyncMock]:
    with mock.patch.object(service, "start_game_for_player", new=mock.AsyncMock(return_value=_snapshot())) as start:
        yield start


def _sign_in(client: TestClient) -> None:
    assert client.post("/api/login", json={"login_key": _LOGIN_KEY}).status_code == _HTTP_NO_CONTENT


def _snapshot() -> schemas.GameSnapshot:
    text = "The gate opens."
    return schemas.GameSnapshot(
        game_id="game-abc",
        setting="Rome",
        transcript=[schemas.TurnEntry(role="narrator", text=text, html=render_narrator_html(text))],
        turn_count=0,
        character=schemas.CharacterInfo(
            name="Player",
            appearance="",
            physical_status="healthy",
            inventory=[],
            known_npcs=[],
            recent_events=[],
            learned_facts=[],
        ),
        world=schemas.WorldView.model_validate(
            {
                "map": {"current": None, "connections": [], "breadcrumb": []},
                "people": [],
                "clock": {"day": 1, "time_of_day": "morning", "hour": 0},
            },
        ),
    )


@allure.story("Personal link")
@allure.title("A valid link signs the browser in with an HttpOnly, Secure, SameSite=Lax cookie")
def test_login_remembers_the_browser(client: TestClient) -> None:
    response = client.post("/api/login", json={"login_key": _LOGIN_KEY})

    cookie = response.headers["set-cookie"].lower()
    assert all(flag in cookie for flag in ("httponly", "secure", "samesite=lax", "max-age=31536000"))
    me = client.get("/api/me")
    assert me.status_code == _HTTP_OK
    assert me.json() == {
        "account_id": _ACCOUNT_ID,
        "email": _EMAIL,
        "plan": "friend_beta",
        "is_admin": False,
        "mature_content": False,
    }


@allure.story("Personal link")
@allure.title("An unknown or revoked link answers 401 and sets no login cookie")
def test_login_rejects_unknown_key(client: TestClient) -> None:
    response = client.post("/api/login", json={"login_key": "revoked"})

    assert response.status_code == _HTTP_UNAUTHORIZED
    assert auth.LOGIN_COOKIE not in client.cookies


@allure.story("Personal link")
@allure.title("Logging out forgets the browser")
def test_logout_forgets_the_browser(client: TestClient) -> None:
    _sign_in(client)

    assert client.post("/api/logout").status_code == _HTTP_NO_CONTENT

    assert client.get("/api/me").status_code == _HTTP_UNAUTHORIZED


@allure.story("Account gate")
@allure.title("{method} {path} answers 401 without a login cookie")
@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/api/me"), ("GET", "/api/games"), ("GET", "/api/character-template"), ("POST", "/api/games")],
)
def test_requires_login(client: TestClient, start_game: mock.AsyncMock, method: str, path: str) -> None:
    response = client.request(method, path, json={"setting": "Rome"})

    assert response.status_code == _HTTP_UNAUTHORIZED
    start_game.assert_not_awaited()


@allure.story("Account gate")
@allure.title("A cookie whose link was turned off stops working and never reaches the game service")
def test_revoked_cookie_is_rejected(client: TestClient, start_game: mock.AsyncMock) -> None:
    client.cookies.set(auth.LOGIN_COOKIE, "revoked")

    assert client.post("/api/games", json={"setting": "Rome"}).status_code == _HTTP_UNAUTHORIZED
    start_game.assert_not_awaited()


@allure.story("Account gate")
@allure.title("POST /api/games answers a retryable 503, not a raw 500, when the account query fails")
def test_account_query_failure_is_503(
    client: TestClient, mock_repo: mock.MagicMock, start_game: mock.AsyncMock
) -> None:
    _sign_in(client)
    mock_repo.accounts.get_by_login_key.side_effect = auth.SQLAlchemyError("connection is closed")

    assert client.post("/api/games", json={"setting": "Rome"}).status_code == _HTTP_SERVICE_UNAVAILABLE
    start_game.assert_not_awaited()


@allure.story("Start game")
@allure.title("POST /api/games plays as the account behind the link")
def test_start_game_uses_account_id(client: TestClient, start_game: mock.AsyncMock) -> None:
    _sign_in(client)

    assert client.post("/api/games", json={"setting": "Rome"}).status_code == _HTTP_CREATED

    params = start_game.await_args_list[0].args[2]
    assert params.player_id == _ACCOUNT_ID
    assert params.plan == "friend_beta"


@allure.story("Start game")
@allure.title("With auth off (local play) no sign-in is needed and play quotas do not apply")
def test_local_play_needs_no_login(client: TestClient, start_game: mock.AsyncMock) -> None:
    app.dependency_overrides[get_cfg] = lambda: Config(beta_auth_required=False)

    assert client.post("/api/games", json={"setting": "Rome"}).status_code == _HTTP_CREATED

    params = start_game.await_args_list[0].args[2]
    assert params.player_id == _LEGACY_PLAYER_ID
    assert params.plan == USER_PLAN_ADMIN


@allure.story("Runtime public config")
@allure.title("GET /api/config/public exposes only feature flags")
def test_public_config_exposes_flags_only(client: TestClient) -> None:
    assert client.get("/api/config/public").json() == {"beta_auth_required": True, "poster_images_enabled": False}


@allure.story("Static shell")
@allure.title("The static UI has the personal-link form and logout, and loads no third-party script")
def test_static_shell_includes_auth_controls(client: TestClient) -> None:
    index = client.get("/").text
    script = client.get("/static/app.js").text

    assert 'id="login-form"' in index
    assert 'id="login-link"' in index
    assert 'id="logout-btn"' in index
    assert '<script src="https://' not in index
    assert '"/api/login"' in script
    assert '"#login="' in script
