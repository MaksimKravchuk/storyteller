---
type: Decision
title: "Two-mode theater turn cycle, Dramaturge removal, layered cast/ DAG and Markdown prompts"
status: stable
governs:
  - cast/director/director.py
  - cast/director/stage.py
  - cast/director/decide.py
  - cast/director/witness.py
  - cast/schemas/action_plan.py
  - cast/schemas/responses.py
  - cast/performers/data_miner.py
  - engine/game_engine.py
  - models/setting.py
  - cast/director/scene_entry.py
  - cast/director/in_scene.py
  - cast/director/reflect.py
  - cast/performers/world_reactor.py
  - cast/schemas/world_effect.py
  - cast/npc/common.py
  - cast/npc/dice.py
  - cast
  - engine/engine_wiring.py
  - interfaces/admin
  - interfaces/web
  - prompts/loader.py
  - prompts/en
  - prompts/ru
  - pyproject.toml
  - .github/workflows/ci.yml
  - tests/test_cast_architecture.py
  - tests/test_turn_cycle.py
  - tests/test_world_reactor.py
  - tests/test_prompt_loader.py
  - tests/prompts/test_render_golden.py
  - tests/prompts/render_golden.json
---

# ADR-0026: Two-mode theater turn cycle, Dramaturge removal, layered cast/ DAG and Markdown prompts

Date: 2026-12-12
Status: Accepted
Decision owner: Max
Related: ADR-0002 (prompt consumer seam), ADR-0003, ADR-0005, ADR-0007 (opening turn), ADR-0016 (cold fallbacks), ADR-0018, ADR-0022 (SSE streaming), ADR-0023, ADR-0025

> **Amended 2026-12-24 by [ADR-0027](0027-retire-benchmarks-and-switch-to-ruff-basedpyright.md):** WPS and `setup.cfg` are being retired, and benchmark evidence means an approved `evals/` run. The turn cycle, the `cast/` layers and the Markdown prompts stand.

## Context

Before this refactoring (branch `refactor/theater-architecture`) every turn ran
through one 675-line `PlanExecutor` in `cast/director_execution.py` (temporarily
`cast/director/execution.py` during the layer migration). It mixed
moderation, routing, clock ticks, scene building, NPC generation, Actors, NPC
autonomy, object interaction, the opt-in Dramaturge rewrite, the Narrator and
chronicling in one class. It needed `WPS211`/`WPS214`/`WPS217` ignores in
`setup.cfg`, and a turn paid for stages it did not need: a MOVE ran Actors and
NPC turns, a TALK could rebuild the scene.

Around it:

- `cast/` was a flat package with ad-hoc imports in both directions; lazy
  function-level imports hid cycles.
- The admin dashboard lived in loose `interfaces/admin*.py` modules next to
  the web package.
- Prompt text sat in Python string literals in `prompts/*_prompts.py` /
  `prompts/*_prompts_ru.py`, so EN/RU parity and prompt review meant diffing
  Python.
- The Dramaturge (off by default, `DRAMATURGE_ENABLED`) was the only reason
  ADR-0022 needed a muted streaming path.
- Graph memory writes were declared `async` and run through `run_sequential`
  even though they never awaited I/O.

## Decision

### 1. Two-mode theater turn cycle

Every turn runs `Decide → [SceneEntry | InSceneTurn] → Narrator (live SSE) → Reflect`
(`cast/director/director.py` `perform_turn`, deps bundled in
`cast/director/stage.py`). `PlanExecutor` and `cast/director/execution.py` are
deleted, and with them the `WPS211`/`WPS214`/`WPS217` ignores for the executor.
Only `cast/director/director.py: WPS211` (the `Director.__init__` signature) remains.

### 2. Phase 1 · Decide (`cast/director/decide.py`)

- One `asyncio.gather` round trip runs `moderate_input`, `Director.route_action`
  and the `AnachronismClassifier`. A moderation hit discards the router output
  and leaves the game state untouched.
- The `AnachronismClassifier` now uses the fast `clients.director` client
  instead of `agent_model` (`engine/engine_wiring.py`), and runs only when
  `player.origin_era` is non-empty.
- Then a synchronous, deterministic clock tick (`tick_time`):
  `EventManager.advance_time` and `NPCBackgroundTicker.tick`. No LLM call, no `await`. On-scene shift
  arrivals and departures (`NPCTicker.tick`) run inside `InSceneTurn` (while
  `SceneEntry` seats on-shift residents via `cast/scene/residents.py`).
- Graph memory writes are synchronous: the fake `async` and `run_sequential`
  are removed. Contest rolls go through one `roll_skill_contest` (`cast/npc/common.py`, on top of `cast/npc/dice.py`).
- `is_scene_entry_turn` picks the Phase 2 mode.

### 3. Phase 2 · two modes

- **Mode A, SceneEntry** (`cast/director/scene_entry.py`): the opening turn,
  `MOVE` to a new place, `SLEEP`, or no current scene. It runs `SceneBuilder`
  (pin, swap in, retire the outgoing scene) and materialises only new NPCs.
  No `Actor`, `NPCTurnResolver` or `WorldReactor`. Then it goes straight to
  the live Narrator. This keeps ADR-0007's build-and-narrate-only opening.
- **Mode B, InSceneTurn** (`cast/director/in_scene.py`): `TALK`, `INTERACT`,
  `ATTACK`, `EXAMINE`, `WAIT`, and a `MOVE` whose targets are all already in
  the scene. It never runs `SceneBuilder` or `NPCGenerator`. It runs the
  dedicated `WorldReactor` (`cast/performers/world_reactor.py`, returns
  `WorldEffect` from `cast/schemas/world_effect.py`, extracted from
  `ItemGenerator`, which keeps only `batch` and `examine`), examinations, the
  addressed `Actor`s plus retaliation, on-sight life-goal promotion, bystander
  `NPCTurnResolver` turns (full autonomous storylines and witness memory), and
  `NPCTicker.tick` (mid-scene shift arrivals/departures), then the live Narrator.

### 4. Phase 3 · Reflect (`cast/director/reflect.py`)

- Variant 3A: after the Narrator, `Reflect` runs `asyncio.gather` over
  `consolidate_scene` (when a scene was retired) and `WorldChronicler` (on
  `SceneEntry` turns) before the DB commit. Both are best-effort.
- `turn_stream.flush()` runs right after the Narrator returns, so the
  `SentenceGate` moderation releases the final sentence to the player before
  Reflect starts. Slow bookkeeping never delays the prose.
- Exception: `WAIT` still chronicles **before** narration (inside InSceneTurn),
  because `wait_context` feeds the Narrator what happened while the player
  waited. `Turn.chronicled` makes sure it runs only once.

### 5. Dramaturge removed

The Dramaturge performer, its config (`DRAMATURGE_ENABLED`,
`DRAMATURGE_MODEL`), prompts, admin setting and benchmark workflow env are
deleted. This supersedes or amends the Dramaturge clauses of:

- **ADR-0003**: the `DRAMATURGE` per-role temperature pin no longer exists.
  The remaining roles are pinned as before.
- **ADR-0016**: the three `cast/dramaturge.py` fallbacks and the Director's
  `dramaturge_execute` fallback are gone. The scene-consolidation fallback
  moved to `cast/director/reflect.py` and stays as decided.
- **ADR-0018**: the defaults apply to `director_model`, `agent_model` and
  `narrator_model` only. There is no `dramaturge_model`.
- **ADR-0022**: the Dramaturge muting path is gone. The guardrail stays:
  `stream_live` and `turn_stream.muted` remain, and any future post-Narrator
  rewrite step must set `stream_live=False` for its path.

### 6. Strict five-layer `cast/` DAG and the `interfaces/` split

- `cast/` is `schemas → scene → npc → performers → director`. A layer imports
  only the layers before it. (The shared reliability counters moved to
  `llm/reliability_metrics.py` on 2026-12-24, so `cast/` has no leaf module.)
- `tests/test_cast_architecture.py` enforces this with `ast`: top-level,
  `TYPE_CHECKING` and function-body imports, relative imports resolved, plus
  a cycle check. It also keeps `interfaces/admin/` thin: no imports of
  `interfaces.web.routes`, `cast.performers` or `cast.director`.
- The admin surface is `interfaces/admin/` (`router.py`, `auth.py`,
  `routes*.py`, `dashboard.html`). The player UI is `interfaces/web/`. Each
  package's `__init__.py` is docstring-only, which WPS 1.6.1 allows.

### 7. Declarative Markdown prompts

- Prompt text lives in `prompts/en/<agent>.md` and `prompts/ru/<agent>.md`:
  10 agents per locale, including `world_reactor.md`.
- `prompts/loader.py` turns them into `PromptTemplate` / `PromptSection`
  objects. The `prompts/*_prompts.py` modules are thin locale accessors.
- The `.md` files ship in the wheel via
  `[tool.hatch.build.targets.wheel] artifacts` in `pyproject.toml`.
- `.github/workflows/ci.yml` no longer ignores `**.md`, which would have
  skipped CI on prompt edits. It ignores only `README.md`, `CLAUDE.md` and
  `AGENTS.md` files.
- Migration fidelity: `tests/prompts/render_golden.json` shows the Markdown
  prompts render char-for-char the same as the old Python templates.

## Rationale

- Each phase does only the work its turn mode needs. Scene entry skips
  Actors, NPC turns and the World Reactor. In-scene turns skip scene and NPC
  generation. Fewer LLM calls per turn means lower latency and cost.
- Running moderation, routing and anachronism in parallel cuts two sequential
  round trips out of every turn. The fast director client is enough for a
  yes/no classification.
- Moving consolidation and chronicling after the flushed narration takes them
  off the player's critical path. They still finish before the DB commit, so
  persisted state is complete.
- The Dramaturge was off by default, never showed a measured quality win, and
  was the only reason the streaming path forked.
- A checked DAG turns hidden import cycles into CI failures and keeps each
  layer testable on its own.
- Markdown prompts can be read, diffed and reviewed as prose, and EN/RU parity
  is visible file by file.

## Alternatives considered

- **Split `PlanExecutor` into helper classes but keep one linear pipeline.**
  Rejected: it removes the lint ignores but keeps paying for stages the turn
  does not need.
- **Reflect before narration (Variant 3B), or fire-and-forget after commit.**
  Before narration delays the prose. Fire-and-forget risks losing chronicle
  and consolidation writes and racing the next turn. 3A keeps both safe.
- **Keep the Dramaturge behind its flag.** Rejected: dead weight in config,
  prompts, admin and the streaming design, with no evidence it helps.
- **Enforce layering with an import-linter dependency.** Rejected: a short
  `ast` test does the job without a new dependency and also catches lazy
  imports.
- **YAML or Jinja prompt files.** Rejected: Markdown sections map one-to-one
  onto `PromptSection`, need no new dependency and read as prose.

## Consequences

### Positive

- The turn cycle reads as four small modules instead of one 675-line class,
  with fewer `setup.cfg` per-file ignores.
- Fewer LLM calls per turn, and the final sentence streams before bookkeeping.
- Layer violations and import cycles in `cast/` fail CI.
- Prompt edits are prose diffs, ship in the wheel and trigger CI.

### Tradeoffs

- Reflect still runs before the response completes, so a slow Chronicler
  delays the commit (not the prose).
- `WAIT` is a special case: it chronicles before narration.
- Every module path in `cast/`, `interfaces/` and `prompts/` moved. Older
  ADRs, docs and agent briefs had to be updated, and historical ADR bodies
  still name pre-refactor paths.
- Prompt structure now depends on the loader's Markdown conventions. A
  malformed heading changes sections silently unless a golden or seam test
  catches it.

### Future-agent guardrails

- Do not run `SceneBuilder` or `NPCGenerator` from `in_scene.py`, or
  `Actor`/`NPCTurnResolver`/`WorldReactor` from `scene_entry.py`. Change
  `is_scene_entry_turn` if the mode boundary has to move.
- Keep the Decide tick synchronous and LLM-free. Keep graph memory writes and
  per-NPC mutations in plain `for` loops, never in `asyncio.gather`.
- Keep `turn_stream.flush()` between the Narrator and Reflect.
- Do not reintroduce a post-Narrator rewrite step without `stream_live=False`
  (ADR-0022).
- Never add an upward or cyclic import in `cast/`, and never suppress
  `tests/test_cast_architecture.py`. Move the code to the right layer instead.
- Edit EN and RU prompt `.md` files together. Run
  `tests/prompts/test_render_golden.py` and the consumer seam tests after any
  prompt change, and only regenerate `render_golden.json` for an intended
  change.
- A new prompt file must sit in `prompts/en/` or `prompts/ru/` so the wheel
  `artifacts` globs pick it up.

## Verification / tests

```bash
uv run pytest tests/test_turn_cycle.py tests/test_cast_architecture.py \
  tests/test_world_reactor.py tests/test_prompt_loader.py \
  tests/prompts/test_render_golden.py tests/prompts/test_consumer_seam_contract.py \
  tests/test_director_narration_stream.py tests/test_director_opening.py tests/test_okf_bundle.py -v
uv build --wheel --out-dir /tmp/storyteller-wheel-check   # wheel has all 20 prompts/{en,ru}/*.md + interfaces/admin/dashboard.html
```

The full deterministic gate from `CLAUDE.md` must pass. Narrative-affecting
changes still need approved benchmark evidence (`run-benchmarks` skill).

## Related files

- `cast/director/director.py`, `cast/director/stage.py`, `cast/director/decide.py`, `cast/director/scene_entry.py`, `cast/director/in_scene.py`, `cast/director/reflect.py`
- `cast/performers/world_reactor.py`, `cast/performers/item_generator.py`, `cast/schemas/world_effect.py`, `cast/npc/common.py`, `cast/npc/dice.py`, `llm/reliability_metrics.py`
- `engine/engine_wiring.py`, `llm/turn_stream.py`
- `interfaces/admin/router.py`, `interfaces/admin/auth.py`, `interfaces/admin/dashboard.html`, `interfaces/web/app.py`
- `prompts/loader.py`, `prompts/en/*.md`, `prompts/ru/*.md`, `pyproject.toml`, `.github/workflows/ci.yml`, `setup.cfg`
- `tests/test_cast_architecture.py`, `tests/test_turn_cycle.py`, `tests/test_world_reactor.py`, `tests/test_prompt_loader.py`, `tests/prompts/render_golden.json`

## Amendment (2026-12-27) — opening facts and departures

The Moscow playtest exposed a mismatch between the narrated morning, the
clock and the inventory. Extract the requested local hour and carried items
during the existing setting call. Apply them once before the opening scene.
An explicit character inventory takes precedence. Saving the resulting clock
and inventory through the existing game state avoids a second copy of the
starting facts and leaves saved games intact.

A farewell can end with travel. Decide uses the routed destination to convert
an unopposed departure into a move before the time tick. A move explicitly
delegated to SceneBuilder leaves incidental local addressees behind. Preserve
ordinary approaches, plans, questions and contested actions.

When the player handles an object and leaves in the same action, route it
as `INTERACT` with `depart_to`. Decide keeps the original targets on the
turn and charges one move. Before SceneEntry the Director resolves the
objects once at the origin, leaving the updated inventory and narration
available to the rest of the turn. SceneEntry still runs no World Reactor.
On a move the Scene Builder uses location-keyed deltas and restores only
the destination's objects. Check inventory, effects and ordering with
`tests/test_turn_cycle.py` and `tests/test_object_state_persists.py`.

Narration must respect the selected scene mode. Inferring travel from finished prose would
leave the map and residents in the old scene.

Keep an overheard conversation in witnesses' memories. The speaker's journal
also filters this private record in older saves. Verify with
`tests/test_data_miner_search_seam.py`, `tests/test_director_routing.py`,
`tests/test_director_dialogue_memory.py` and `tests/test_web_character.py`.
