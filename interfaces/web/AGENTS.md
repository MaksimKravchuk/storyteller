---
type: Component
title: Web Interface
description: FastAPI player web UI and web-facing schemas, routes, services, and static assets.
resource: interfaces/web/
tags: [interfaces, fastapi, web]
---

# Directory Instructions

Root `AGENTS.md` and `CLAUDE.md` remain authoritative. This file adds local
context for `interfaces/web/`.

# Boundary

`interfaces/web/` exposes Storyteller through FastAPI routes and browser assets.
It translates HTTP to engine/repository calls and builds player-facing DTOs.
Moderation, turn logic and persistence rules stay in `safety/`,
[engine](/engine/AGENTS.md) and [db](/db/AGENTS.md).

# Contents

- `app.py` — `create_app()`: routers, player-id middleware, `/static` mount,
  player-error handlers, generic 500 handler.
- `routes.py` — thin handlers: app shell/PWA/probes, game start and actions,
  SSE turn stream (ADR-0022), beta feedback; `routes_library.py` — story
  library and posters; `auth_routes.py` — auth and public config.
- `service.py` — business logic behind routes (start/turn, restore and
  snapshots, feedback); `service_library.py` — library; `service_poster.py` —
  poster illustration (ADR-0020); `runtime.py` runs start/turn with
  persistence.
- `deps.py` — cached `get_cfg`, session factory, `get_repo`, player cookie,
  and the beta player-identity dependencies.
- `auth.py`, `beta_policy.py` — Supabase auth and auth DTOs; beta access,
  quotas, spend budget and `player_lock`.
- `errors.py` — `PlayerFacingError` family (each carries its HTTP status and
  detail) and `handle_player_error`.
- `action_stream.py` — SSE response for one turn (ADR-0022).
- `schemas.py`, `view_schemas.py` — Pydantic request/response and view DTOs;
  `views.py` builds `CharacterInfo` / `WorldView` (ADR-0006).
- `player_gestures.py` — server-side gesture → localized action phrase
  (ADR-0010).
- `transcript.py`, `playbill.py`, `runner.py` — rendering, library playbills
  and cards (ADR-0020), uvicorn server builder.

# Local Rules

- Keep route/service behavior above [engine](/engine/AGENTS.md).
- Verify player-facing layout in a browser for UI changes.
- Keep static asset changes scoped under [static assets](/interfaces/web/static/AGENTS.md).
- Test routes with `TestClient` and `app.dependency_overrides` on
  `deps.get_repo` / `get_cfg` (see `tests/test_web_api.py`); no real DB.

# Patterns

- Service errors subclass `errors.PlayerFacingError` (status + detail on the
  class); handlers do not catch them — `app.create_app` registers
  `errors.handle_player_error`, and `action_stream.py` reuses
  `errors.http_answer`. Add new service errors there, not per route.
- New per-turn data rides `GameSnapshot` / `ActionResponse` (`WorldView`),
  not a new endpoint (ADR-0006).
- NPC names shown to the player come only from
  `NPCCard.label_for_player` (ADR-0006, ADR-0010).
- Restore engines through `service.restore_engine`, which calls
  `engine.session_ops.restore_engine_with_admin_settings`.
- Spend-producing work runs under `beta_policy.player_lock(player_id)`.

# Anti-patterns

- Do not let the client send natural-language for taps; it sends a gesture
  and `player_gestures.py` composes the phrase server-side (ADR-0010).
- Do not resume web games outside
  `engine.session_ops.restore_engine_with_admin_settings`: it applies the current
  `admin_settings` model/search overrides. Bare `create_engine` +
  `restore_session` is the env-only benchmark path; web resumes that used it
  skipped the overrides (commit eb30c09).
- Do not drop buffered AI-call logs on a failed turn; `runtime.py`
  `_commit_failed_spend` keeps them so the budget gate sees the spend
  (commit 711d765).
- Do not return exception text to the player; `app.py` and
  `action_stream.py` send generic details (ADR-0022).
- Do not change the non-streamed `POST .../actions` contract; `done` must
  carry the same `ActionResponse` (ADR-0022).

# Related

- [Interfaces](/interfaces/AGENTS.md)
- [DB](/db/AGENTS.md)
- [Engine](/engine/AGENTS.md)
