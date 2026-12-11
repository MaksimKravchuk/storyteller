"""Friends beta gates for web gameplay: kill switch, budget, per-player quotas, and per-player locks."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import AsyncIterator

from config import Config
from costs.reports import build_cost_summary
from db.repository import GameRepository
from defaults.entitlements import DEFAULT_USER_PLAN, quota_settings_for_plan
from interfaces.web.errors import PlayerFacingError

_HARD_STOP_REASONS = ("beta_disabled", "global_budget_exhausted")
_HTTP_SERVICE_UNAVAILABLE = 503
_HTTP_TOO_MANY_REQUESTS = 429
_locks: dict[str, asyncio.Lock] = {}


class _BetaLimits:
    """Messages and fixed windows for friends beta policy checks."""

    budget_message = "Storyteller beta is paused while we review usage. Please try again later."
    friendly_quota_message = (
        "You have reached the Friends Beta play limit for now. Please try again after your quota resets."
    )
    seconds_per_day = 86_400
    days_per_week = 7


class BetaAccessDeniedError(PlayerFacingError):
    """Raised when beta policy blocks gameplay before engine work starts.

    A kill switch or exhausted global budget answers 503; a per-player quota answers 429.
    """

    def __init__(self, message: str, *, reason: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.detail = message
        self.status_code = _HTTP_SERVICE_UNAVAILABLE if reason in _HARD_STOP_REASONS else _HTTP_TOO_MANY_REQUESTS


class BetaPolicy:
    """Enforce beta kill switch, budget, and per-player quotas."""

    def __init__(self, repo: GameRepository, cfg: Config) -> None:
        self._repo = repo
        self._cfg = cfg

    async def ensure_open(self) -> None:
        """Enforce global kill switch and budget before engine work."""
        if not self._cfg.beta_enabled:
            raise BetaAccessDeniedError(self._cfg.beta_kill_message, reason="beta_disabled")
        budget = _decimal_budget(self._cfg)
        if budget <= 0:
            raise BetaAccessDeniedError(
                _BetaLimits.budget_message,
                reason="global_budget_exhausted",
            )
        if await self._estimated_total_spend() >= budget:
            raise BetaAccessDeniedError(
                _BetaLimits.budget_message,
                reason="global_budget_exhausted",
            )

    async def ensure_active_game_quota(self, player_id: str, plan: str = DEFAULT_USER_PLAN) -> None:
        """Block new games once a player reaches the active-game quota."""
        quotas = quota_settings_for_plan(self._cfg, plan)
        if quotas.max_active_games is None:
            return
        active_games = await self._repo.sessions.count_active_web(player_id)
        if active_games >= quotas.max_active_games:
            raise BetaAccessDeniedError(
                _BetaLimits.friendly_quota_message,
                reason="max_active_games",
            )

    async def ensure_turn_quota(self, player_id: str, plan: str = DEFAULT_USER_PLAN) -> None:
        """Block player turns once daily or weekly turn quotas are exhausted."""
        quotas = quota_settings_for_plan(self._cfg, plan)
        await self._ensure_turn_window(player_id, 1, quotas.daily_turn_quota, "daily_turn_quota")
        await self._ensure_turn_window(
            player_id,
            _BetaLimits.days_per_week,
            quotas.weekly_turn_quota,
            "weekly_turn_quota",
        )

    async def _estimated_total_spend(self) -> Decimal:
        """Return current estimated beta spend from AI log aggregates."""
        rows = await self._repo.ai_logs.usage_by_model()
        summary = build_cost_summary(rows, self._cfg)
        return Decimal(summary["total"]["estimated_cost_usd"])

    async def _ensure_turn_window(self, player_id: str, days: int, quota: int | None, reason: str) -> None:
        """Block a player who has used the rolling ``days``-day turn quota; a ``None`` quota is unlimited."""
        if quota is None:
            return
        now = datetime.now(UTC)
        turns_used = await self._repo.ai_logs.turn_count_for_user(
            player_id,
            start_at=now - timedelta(days=days),
            end_at=now + timedelta(seconds=_BetaLimits.seconds_per_day),
        )
        if turns_used >= quota:
            raise BetaAccessDeniedError(_BetaLimits.friendly_quota_message, reason=reason)


def _decimal_budget(cfg: Config) -> Decimal:
    """Parse configured budget; invalid values fail closed at zero budget."""
    try:
        return Decimal(str(cfg.beta_global_budget_usd))
    except (InvalidOperation, ValueError):
        return Decimal("0")


@asynccontextmanager
async def player_lock(player_id: str) -> AsyncIterator[None]:
    """Serialize quota checks and spend-producing work per beta player.

    Best-effort and in-process: this prevents local concurrent requests from passing quota
    checks together before either request has persisted its active game or turn usage.
    """
    lock = _locks.setdefault(player_id, asyncio.Lock())
    async with lock:
        yield
