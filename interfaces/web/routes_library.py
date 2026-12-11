"""HTTP routes for the player's story library and its poster illustrations (ADR-0020).

Absent or foreign ids are hidden as 404, either by returning ``None``/``False`` from the service
or by raising a ``PlayerFacingError`` the app-wide handler renders.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from config import Config
from db.repository import GameRepository
from interfaces.web import deps, errors, service_library, service_poster
from interfaces.web.schemas import GameSnapshot
from interfaces.web.view_schemas import GameListResponse

router = APIRouter()
PlayerIdDep = Annotated[str, Depends(deps.get_beta_player_id)]
CfgDep = Annotated[Config, Depends(deps.get_cfg)]
RepoDep = Annotated[GameRepository, Depends(deps.get_repo)]

# A story's illustration is painted once and never replaced.
_IMAGE_CACHE_CONTROL = "private, max-age=31536000, immutable"


@router.get("/api/games", response_model=GameListResponse)
async def list_games(
    player_id: PlayerIdDep,
    repo: RepoDep,
) -> GameListResponse:
    """Return the caller's non-archived story library."""
    return await service_library.list_games_for_player(repo, player_id)


@router.get("/api/games/{game_id}", response_model=GameSnapshot)
async def get_game(
    game_id: str,
    player_id: PlayerIdDep,
    cfg: CfgDep,
    repo: RepoDep,
) -> GameSnapshot:
    """Return one caller-owned game snapshot, hiding absent/foreign ids as 404."""
    snapshot = await service_library.get_snapshot_for_player_game(repo, cfg, player_id, game_id)
    if snapshot is None:
        raise errors.GameNotFoundError(game_id)
    return snapshot


@router.post("/api/games/{game_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
async def archive_game(
    game_id: str,
    player_id: PlayerIdDep,
    repo: RepoDep,
) -> None:
    """Archive one caller-owned game, hiding absent/foreign ids as 404."""
    if not await service_library.archive_game_for_player(repo, player_id, game_id):
        raise errors.GameNotFoundError(game_id)


@router.post("/api/games/{game_id}/poster", status_code=status.HTTP_201_CREATED)
async def paint_poster(
    game_id: str,
    player_id: PlayerIdDep,
    cfg: CfgDep,
    repo: RepoDep,
) -> dict[str, bool]:
    """Paint the one illustration for a caller-owned story's playbill."""
    await service_poster.illustrate_poster(repo, cfg, player_id, game_id)
    return {"has_poster_image": True}


@router.get("/api/games/{game_id}/poster")
async def get_poster(
    game_id: str,
    player_id: PlayerIdDep,
    repo: RepoDep,
) -> Response:
    """Return a caller-owned story's illustration, hiding absent/foreign ids as 404."""
    image = await repo.web_games.posters.get_image_for_player(player_id, game_id)
    if image is None:
        raise errors.PosterError(game_id)
    return Response(content=image.image_bytes, media_type=image.mime, headers={"Cache-Control": _IMAGE_CACHE_CONTROL})
