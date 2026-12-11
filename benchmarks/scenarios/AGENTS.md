---
type: Component
title: Benchmark Scenarios
description: Deterministic scenario definitions, scripts, expected elements, and seeded states for narrative-quality checks.
resource: benchmarks/scenarios/
tags: [benchmarks, scenarios, evaluation]
---

# Directory Instructions

Root `AGENTS.md` and `CLAUDE.md` remain authoritative. This file adds local
context for `benchmarks/scenarios/`.

# Boundary

`benchmarks/scenarios/` owns deterministic benchmark scenario modules: seed
state, scripted player actions, and scoring rubrics. Running, judging, and
archiving belong in `benchmarks/harness/`.

# Contents

- `_registry.py` — `ALL_SCENARIOS` (auto-discovered, sorted by id) and
  `get_scenario(id)`.
- `_shared.py` — `NPCSpeaksOn` predicate, `npc_name_matches`,
  `EVIDENCE_QUOTE_CHAR_BUDGET`, and the `deterministic(...)` / `judged(...)`
  `Element` constructors.
- `_builders.py` — seed-state builders: `Seed` + `seed_state()`,
  `rome_setting()`, `make_location()`, `make_npc()`, `place_npc()`,
  `make_scene()`, `add_witnessed_fact()`, `add_open_thread()`.
- `_autonomy_common.py` / `_autonomy_clash.py` — the Forum Taberna staging and
  Brutus/Marcus cast, and the clash/outcome detectors, shared by the
  `npc_autonomy_*` scenarios.
- `<scenario_id>.py` — one flat module per scenario exposing `SCENARIO`,
  `build_state()`, `SCRIPT` and `ELEMENTS`. Private rubric helpers stay in the
  module (e.g. `_LANDMARK_ALIASES`).
- `memory_follow_up_marcus_graph_only.py` reuses Marcus's script and elements
  and only swaps the seed state.

# Local Rules

- Each scenario module should keep state, script, expected elements, and
  scenario registration explicit, in that order.
- Release-relevant scenario additions need an approved run and rubric output.
- Keep shared scenario helpers generic and deterministic.
- The module file name must equal `SCENARIO.id`; baselines and archives
  are keyed by that id.
- Unit-test deterministic predicates offline
  (`tests/test_benchmarks_scenario_elements.py`,
  `tests/test_benchmarks_memory_return_visit.py`).

# Patterns

- New scenario: copy `memory_follow_up_marcus.py`. Discovery needs only a
  public (non-underscore) module exposing `SCENARIO`; do not edit
  `_registry.py`. Build the seed with `_builders.seed_state(Seed(...))` and the
  rubric with `_shared.deterministic` / `_shared.judged`.
- Seed ids with `benchmarks._uuid_helpers.make_uuid("npc-...")`, as in
  `memory_follow_up_marcus.py`.
- `build_state()` must build a fresh `GameState` on every call
  (`tests/test_benchmarks_registry.py::test_build_state_is_idempotent`).
- Prefer deterministic `Element`s over judge calls where a fact can be checked
  in code: `NPCSpeaksOn`, snapshot helpers from `benchmarks/harness/snapshots.py`.
- Reuse judge specs from `benchmarks/harness/prose_quality.py`
  (`escalation_guard_assault.py`).

# Anti-patterns

- Putting a fixed-set membership test on the judge panel: it adds cost and
  judge noise. `scene_builder_re_entry_consistency` made it deterministic with
  `_LANDMARK_ALIASES` (ADR-0013;
  `tests/test_benchmarks_scene_builder_predicate.py`).
- Adding a per-scenario import to `_registry.py`; it defeats discovery and the
  module-import budget.
- Re-implementing "NPC X spoke on turn N" per scenario instead of
  `_shared.NPCSpeaksOn`, or hand-assembling `Setting`/`Location`/`Scene`/
  `GameState` boilerplate instead of `_builders`.
- Changing a pinned scenario's script or rubric without re-pinning: the
  baseline in `benchmarks/baselines/` stops being comparable (ADR-0002).

# Related

- [Benchmarks](/benchmarks/AGENTS.md)
- [Benchmark harness](/benchmarks/harness/AGENTS.md)
- [Benchmark tests](/tests/benchmarks/AGENTS.md)
