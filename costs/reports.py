"""Spend report construction from aggregated AI call usage."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from config import Config
from costs.model_pricing import calculate_call_cost_usd


def _money(amount: Decimal) -> str:
    return format(amount.quantize(Decimal("0.000001")), "f")


@dataclass
class _Totals:
    cost: Decimal = Decimal("0")
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    missing_usage: int = 0
    unpriced_calls: int = 0

    def payload(self, *, with_total_tokens: bool = False) -> dict[str, Any]:
        total_tokens = {"total_tokens": self.prompt_tokens + self.completion_tokens} if with_total_tokens else {}
        return {
            "estimated_cost_usd": _money(self.cost),
            "call_count": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            **total_tokens,
            "missing_usage_count": self.missing_usage,
            "unpriced_call_count": self.unpriced_calls,
        }


def build_cost_summary(rows: list[dict[str, Any]], cfg: Config) -> dict[str, Any]:
    """Build a prompt-free cost summary from usage aggregate rows."""
    total = _Totals()
    by_user: defaultdict[str, _Totals] = defaultdict(_Totals)
    by_model: defaultdict[str, _Totals] = defaultdict(_Totals)
    report_rows: list[dict[str, Any]] = []
    for row in rows:
        prompt_tokens = int(row.get("prompt_tokens") or 0)
        completion_tokens = int(row.get("completion_tokens") or 0)
        calls = int(row.get("call_count") or 0)
        missing_usage = int(row.get("missing_usage_count") or 0)
        model = row.get("model")
        cost = calculate_call_cost_usd(model, prompt_tokens, completion_tokens, cfg)
        for totals in (total, by_user[str(row.get("user_id") or "unattributed")], by_model[str(model or "unknown")]):
            totals.cost += cost.cost_usd
            totals.calls += calls
            totals.prompt_tokens += prompt_tokens
            totals.completion_tokens += completion_tokens
            totals.missing_usage += missing_usage
            totals.unpriced_calls += calls if cost.unpriced else 0
        report_rows.append(
            {
                "user_id": row.get("user_id"),
                "session_id": row.get("session_id"),
                "game_state_id": row.get("game_state_id"),
                "utc_day": row.get("utc_day"),
                "model": model,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
                "call_count": calls,
                "estimated_cost_usd": _money(cost.cost_usd),
                "unpriced": cost.unpriced,
                "missing_usage_count": missing_usage,
                "started_at": row.get("started_at"),
                "ended_at": row.get("ended_at"),
            }
        )
    return {
        "total": total.payload(with_total_tokens=True),
        "by_user": _buckets(by_user),
        "by_model": _buckets(by_model),
        "rows": report_rows,
    }


def _buckets(groups: Mapping[str, _Totals]) -> list[dict[str, Any]]:
    return [{**groups[key].payload(), "key": key} for key in sorted(groups)]
