---
type: Decision
title: "Sign in with a personal link; remove Supabase Auth"
status: stable
governs:
  - docs/studio/09-founder-decision-register.md
  - docs/studio/08-fly-release-rollback.md
  - interfaces/web/auth.py
  - interfaces/web/auth_routes.py
  - interfaces/web/deps.py
  - interfaces/web/static/app.js
  - interfaces/admin/auth.py
  - interfaces/admin/make_admin.py
  - interfaces/admin/routes_beta.py
  - db/repo_accounts.py
  - alembic/versions/c8d9e0f1a2b3_replace_supabase_with_login_links.py
---

# ADR-0028: Sign in with a personal link; remove Supabase Auth

Date: 2026-12-24
Status: Accepted
Decision owner: Max
Related: D002 in `docs/studio/09-founder-decision-register.md`, ADR-0021 (its admin role gate and Fly boot guard stay)

## Context

Supabase was used only for sign-in: it held no game data, and stories live in Storyteller's own Postgres. Around it grew five login flows (password, sign-up, reset, email code, invite gate), a script from a CDN, JWT/JWKS verification and a daily keepalive workflow. On 2026-12-24 the Supabase project had one user, who last signed in on 2026-10-25. The keepalive had failed every day since 2026-11-12, at the end because the project's host name did not resolve. **Inferred:** the free project was paused, so nobody could sign in.

Max asked for something simpler because testing the game was a chore, and chose personal links on 2026-12-24.

## Decision

1. **A personal link is the only credential.** It is `https://<host>/#login=<key>`, with a random 256-bit key. The key sits in the URL fragment, so it does not reach server logs or `Referer`. The page posts it to `POST /api/login`, which sets an HttpOnly, Secure, SameSite=Lax cookie for a year, then removes it from the address bar. The key can also be pasted into the sign-in form, for an installed PWA that does not share cookies with the browser.
2. **Only `SHA-256(key)` is stored**, in `accounts.login_key_hash`. The link is shown once, when created. Each account has one link; creating a new one or turning it off signs that player out everywhere, except that an admin who replaces their own link stays signed in in that browser.
3. **An account is the invite.** Admins create accounts and links in the dashboard. `beta_invites`, `accounts.supabase_user_id`, the `SUPABASE_*` settings, PyJWT and the keepalive workflow are removed. The migration turns open invites into accounts without a link.
4. **The first admin comes from the server shell:** `python -m interfaces.admin.make_admin EMAIL` grants `is_admin` and the uncapped `admin` plan, and prints the link.
5. **Local play (`BETA_AUTH_REQUIRED` off) has no sign-in and no play quotas.** The global budget still applies.

## Rationale

- One tap to sign in, and no outside service whose outage locks players and admins out.
- Stories still belong to an account, so they follow the player to any device where the link is opened.
- There are no passwords to protect or reset, which was the reason D002 gave for using an outside provider.

## Alternatives considered

- **Keep Supabase with email codes only.** Least change, but keeps the dependency that broke.
- **One shared code for everyone.** Least code, but stories stay in one browser, access cannot be withdrawn from one person, and it brings back the shared admin secret ADR-0021 removed.
- **Own email + password.** Familiar, but Storyteller would own password security and manual resets.

## Consequences

- Whoever gets a link can play as that player, and an admin's link opens the dashboard. Replace the link if it leaks.
- A lost link cannot be recovered, only replaced, which signs out the player's other devices.
- Players cannot register themselves. Revisit before a public launch.
- Releases from before this change need an Alembic downgrade to `b7c8d9e0f1a2`; the original Supabase user ids are not restored.

What future agents must preserve:

- Never log a login key, store it unhashed, or put it in a URL path or query.
- Never return `login_key_hash` from an API.
- State-changing routes must not be `GET`: the SameSite=Lax cookie is the CSRF protection.
- Keep ADR-0021's `accounts.is_admin` gate, its 401/403 split and the Fly boot guard.

## Verification

- `tests/test_web_auth.py`, `tests/test_admin_auth.py`, `tests/test_admin_login_links.py` cover sign-in, the gates and link management.
- `tests/db/test_repo_login_links.py` covers the key lifecycle in Postgres and the migration in both directions.
