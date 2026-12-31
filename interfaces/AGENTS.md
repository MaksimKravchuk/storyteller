---
type: Component
title: Interfaces
description: HTTP-facing player and admin surfaces for running and inspecting Storyteller.
resource: interfaces/
tags: [interfaces, web, admin]
---

# Directory Instructions

Root `AGENTS.md` and `CLAUDE.md` remain authoritative. This file adds local
context for `interfaces/`.

# Boundary

`interfaces/` owns HTTP-facing player and admin surfaces. It should stay above
[engine](/engine/AGENTS.md) and [db](/db/AGENTS.md) boundaries. The player UI
is FastAPI under `web/`; the admin dashboard under `admin/` is a FastAPI router
mounted at `/admin` inside the same app (one process, one port, one auth stack).
The Telegram and CLI clients were retired. New player clients need an explicit
product decision and consumer-side tests, as described in
[ADR-0004](/docs/decisions/0004-retire-telegram-and-cli-player-clients.md).

# Contents

- `admin/router.py` — the `/admin` router: the dashboard page, the `_ROUTES`
  table and `_build_router()`, which gates `/admin/api/*` with
  `Depends(require_admin)`.
- `admin/auth.py` — `require_admin` dependency (401/403).
- `admin/route_helpers.py` — `get_cfg`, `open_repo`, `session_scope`,
  `error_response`, `parse_body` shared by handlers.
- `admin/routes.py` — sessions, users and per-session detail handlers.
- `admin/routes_beta.py` — login links, feedback review/CSV, cost summary
  and reliability.
- `admin/routes_settings.py` — API-key status, per-role model overrides and
  the search provider (with their Pydantic request models).
- `admin/dashboard.html` — single-file vanilla HTML/JS dashboard.
- `web/` — the player web UI (see its own AGENTS.md).

# Local Rules

- Do not reach into performer internals from route code.
- `admin/` must not import `web/routes*` or `cast.performers` /
  `cast.director` (enforced by `tests/test_cast_architecture.py`).
- No re-export facades: `admin/__init__.py` and
  `web/__init__.py` hold only a docstring; import from the submodule.
- Web or admin UI changes need a local app demo and screenshot or notes in the
  PR.
- Admin `/admin/api/*` routes are gated by the account admin role (ADR-0021)
  through the `require_admin` dependency on the `api` sub-router; any route
  that needs auth must be registered there.

# Patterns

- Admin handlers open the DB through
  `helpers.open_repo(request)` / `session_scope(request)` and
  return plain dicts (FastAPI's `jsonable_encoder` handles UUIDs, datetimes
  and Decimals; `_ROUTES` registers them with `response_model=None`). Error
  replies are `{"error": ...}` via `helpers.error_response`.
  Copy `admin/routes.py`.
- POST bodies are Pydantic models parsed with `helpers.parse_body`
  so the 400 `{"error": ...}` contract stays (FastAPI body binding would
  answer 422).
- Register a new route as one row in the `_ROUTES` table in `admin/router.py`.
- Keep a feature's helpers in its route module; split out only genuinely
  shared code (`admin/route_helpers.py`).
- Allowed admin values come from their owner, e.g.
  `db.repo_settings.ALLOWED_SEARCH_PROVIDERS`.

# Anti-patterns

- Do not reintroduce a shared admin token (`ADMIN_TOKEN` was removed by
  ADR-0021); auth is the personal login cookie plus `accounts.is_admin`
  (ADR-0028).
  `tests/test_admin_auth.py` covers the 401/403 cases.
- Do not put player- or LLM-derived text into `admin/dashboard.html` via
  `innerHTML` without `escapeHtml()` (commit 711d765 fixed this).
- Do not compute admin settings overrides in interface code; resume goes
  through `engine.session_ops.restore_engine_with_admin_settings` (commit eb30c09 fixed overrides being
  skipped on resume).

# Related

- [Web interface](/interfaces/web/AGENTS.md)
- [DB](/db/AGENTS.md)
- [Engine](/engine/AGENTS.md)
