---
type: Decision
title: "Retire benchmarks/ in favour of evals/, and replace flake8/wemake/mypy with ruff + basedpyright"
status: stable
governs:
  - evals
  - cast/npc/dice.py
  - engine/factory.py
  - pyproject.toml
  - .pre-commit-config.yaml
  - .github/workflows/ci.yml
  - .claude/hooks/lint-python.sh
  - CLAUDE.md
  - AGENTS.md
---

# ADR-0027: Retire `benchmarks/` in favour of `evals/`, and replace flake8/wemake/mypy with ruff + basedpyright

Date: 2026-12-24
Status: Accepted
Decision owner: Max (approved both parts on 2026-12-24)
Related: PR #403, PR #404; supersedes ADR-0002 (benchmark auto-compare), ADR-0003, ADR-0009, ADR-0013, ADR-0016 (golden snapshots); amends ADR-0002 (reliability metering), ADR-0015, ADR-0016 (cold fallbacks), ADR-0018, ADR-0019 (judge panel), ADR-0023, ADR-0024, ADR-0026

These are two decisions in one record because they serve one goal: a smaller
codebase whose tools do not generate code of their own.

## Context

### Benchmarks

`benchmarks/` had grown into a second product: a CLI, a scoring harness, a
six-model judge panel, a Bayesian comparison layer, pinned baselines, golden
snapshots and four workflows. By December 2026 it no longer gave a signal worth
that cost:

- **It measured the wrong engine.** All 11 pinned baselines date from 2026-06-22
  and record a GPT-5.4 engine. ADR-0018 moved production to `gpt-6-luna` in
  September, and the PR workflow stayed on GPT-5.4 to match the baselines. The
  re-pin that ADR-0018 and ADR-0019 planned never happened.
- **Its noise floor could not be refreshed.** `noise-floor-recalibration.yml` was
  invalid YAML in September. The scheduled runs on 2026-11-01 and 2026-12-02 ran
  for 34 and 43 minutes and failed; the December run left no `.calibration.json`.
- **A replacement exists.** PR #403 and PR #404 added `evals/`: plain pytest
  tests that drive the real engine, ask one yes/no question per check, require a
  verbatim quote for every YES, and ship labelled examples that test the judge.

### Linting

wemake-python-styleguide (WPS) limits module, function and expression size and
bans f-strings. The code was shaped to satisfy it. In non-test code, with
`benchmarks/` already removed and `evals/` not counted:

- 385 private functions are referenced exactly once in their module. They hold
  4,266 of 22,619 lines.
- 173 `.format()` calls against 36 f-strings.

Not every one of those helpers is bad, but the linter gives no way to choose. The
limits also needed per-file exemptions in `setup.cfg`, mostly for tests.

## Decision

### 1. `evals/` replaces `benchmarks/`

- Delete `benchmarks/`, `tests/benchmarks/`, the `tests/test_benchmarks_*.py`
  modules, the four benchmark workflows, the `run-benchmarks` skill and all
  committed results and baselines. Git history is the archive.
- LLM-judged narrative checks live in `evals/` and nowhere else.
  - `uv run pytest evals -m eval` plays scenarios through the engine.
  - `uv run pytest evals -m eval_calibration` tests the judge on fixed text.
- Both markers stay out of the default pytest run. Both cost money, so agents
  need Max's approval to run them. No workflow runs them.
- An eval passes or fails on its own assertion. There are no scores, baselines,
  noise floors or ratchets.
- The dice seed from ADR-0015 stays. `evals/runner.py` is now its only installer.
- Evals do not pin temperature. The `temperature_override` parameter of
  `create_engine` has no caller left outside tests; delete it with its tests.

### 2. ruff + basedpyright replace flake8, wemake and mypy

- ruff is the only linter and formatter. basedpyright is the only type checker.
- Remove `flake8`, `wemake-python-styleguide` and `mypy` from dependencies,
  pre-commit, CI, hooks and docs. Delete `setup.cfg` and the `fix-wps` skill.
- All configuration lives in `pyproject.toml`, with an explicit ruff `select` and
  an explicit basedpyright `typeCheckingMode`. Neither may rely on tool defaults:
  the current ruff config has no `select`, so removing flake8 alone would leave
  only ruff's small default set, and basedpyright's default mode is strict.
- Refactoring targets the new tools directly. Do not first make code pass WPS.
- The rule against suppressing violations stands and now covers ruff and
  basedpyright: no new ignores, `# noqa`, `# type: ignore` or `# pyright: ignore`
  without Max's approval.

The chosen configuration (`pyproject.toml` is the source of truth):

- ruff: `E W F I UP` (style, imports, modern syntax), `B ASYNC PLE LOG` (likely
  bugs), `C4 SIM RET PIE PERF RUF` (simpler code), `C90` with a complexity limit
  of 12. Three groups are off with a reason next to them: `RUF001-003` (Cyrillic
  text), `RUF012` (pydantic copies mutable defaults), `SIM905` (word lists).
- basedpyright: `strict` for production packages, `standard` for `tests/` and
  `evals/`, where mocks are untyped by nature. `Any` is allowed at real
  boundaries (LLM replies, JSONB rows, SDK objects), not as a shortcut for a
  known domain type.

### 3. Effect on earlier decisions

| ADR | Effect |
|---|---|
| 0002 benchmark auto-compare | Superseded |
| 0003 temperature pinning | Superseded |
| 0009 PR comparison comment | Superseded |
| 0013 Bayesian layer and panel | Superseded |
| 0016 golden snapshots | Superseded |
| 0002 reliability metering | Production metering stands. Capture in benchmark archives and the `reliability-report` command are gone |
| 0015 dice seed | The seed and per-task seeding stand. The installer moves to `evals/runner.py` |
| 0016 cold fallbacks | Stands. Future evidence comes from `turn_events` in the database |
| 0018 `gpt-6-luna` defaults | Decisions 3 and 4 (benchmark pins, panel) and the benchmark follow-up end. The rest stands |
| 0019 judge panel | The roster, cap and recalibration plan end. The wire rules and the default eval judge stand |
| 0023, 0024 | The decisions stand. Their benchmark references change as noted in each record |
| 0026 | The turn cycle and `cast/` layers stand. References to WPS and benchmark evidence are replaced by this record |

Where any other ADR asks for benchmark evidence, read "an approved `evals/` run".
Where one lists flake8 or mypy in the gauntlet, read "basedpyright". Those
records are otherwise unchanged.

## Rationale

- **A wrong signal is worse than none.** PR comments compared two GPT-5.4 runs
  while players got `gpt-6-luna`.
- **A pass/fail question with a quote can be checked by hand.** A posterior over
  panel scores could not.
- **Paired cases replace statistics where possible.** For example, Marcus must
  recall the theft with the memory and must not without it. That shows cause
  without a noise floor.
- **A linter should catch defects, not set the architecture.** ruff catches real
  errors quickly, and basedpyright checks types more strictly than our mypy
  setup. Function size becomes a review question.

## Alternatives considered

### Re-pin and repair the benchmarks

Follow the ADR-0018 and ADR-0019 plans: fix recalibration, run it on
`gpt-6-luna`, re-pin everything. Rejected: it is paid work that repeats at every
model change, to keep a harness that `evals/` already covers for most scenarios.

### Keep both, or keep only the PR comment

Rejected: two judges and two sets of scenarios would drift apart. The comment
depends on the harness, the panel and the baselines, so nothing could be deleted.

### Relax wemake instead of removing it

Raise the limits or disable the worst rules. Rejected: that had already begun
(`max-module-members` went from 7 to 15), and each step needs another exemption.

### ruff with mypy

A smaller change. Not chosen: Max asked for basedpyright, and one refactoring
pass can meet the new type rules at the same time.

## Consequences

Positive:

- The benchmark removal deletes about 58,000 lines, most of them committed
  results.
- One place for narrative checks, one linter and formatter, one type checker, one
  config file.

Tradeoffs:

- **No automatic narrative check on PRs.** The benchmark comment is gone and
  evals run only by hand. A prompt regression can merge unless someone runs them.
- **Two scenarios have no eval yet.** `npc_autonomy_emergent_vendetta` (the
  Chronicler creates a KILL goal by itself) and `npc_autonomy_grudge_formed` (the
  ADR-0024 write-back) were not migrated. Unit tests cover the write-back, but
  nothing checks either one end to end with a real LLM.
- **No trend over releases.** Evals keep no history, and one run can still fail
  by chance.
- **No size limit**, only a complexity limit. Module and function length are review questions.
- basedpyright will report errors that mypy ignored, so the switch needs real
  type fixes.

What future agents must preserve:

- Do not rebuild scoring, baselines or a judge panel inside `evals/`. A new check
  is one pytest module with a yes/no question.
- Every judged eval needs an `eval_calibration` test with labelled YES and NO
  examples. A YES without a verified quote stays an error, never a NO.
- Do not add evals to CI or to the default pytest run without Max's approval.
- Never install a dice seed in production code.
- Do not bring back flake8, wemake or mypy, or add a second linter or type
  checker beside ruff and basedpyright.
- Do not split a function or extract a constant only to satisfy a size limit.

## Verification / tests

Benchmark removal:

```bash
git ls-files benchmarks tests/benchmarks        # prints nothing
uv run pytest tests/test_okf_bundle.py tests/test_evals.py tests/test_dice.py -v
```

Tool switch. It is done when these pass and `git grep -nE "flake8|wemake|mypy" -- ':!docs/decisions'` finds no live
instruction or config:

```bash
uv run ruff check . && uv run ruff format --check . && uv run basedpyright && \
uv run pytest tests/ --ignore=tests/e2e
```

## Related files

- `evals/judge.py`, `evals/runner.py`, `evals/test_*.py`, `tests/test_evals.py`
- `cast/npc/dice.py`, `engine/factory.py`
- `pyproject.toml`, `.pre-commit-config.yaml`, `.github/workflows/ci.yml`, `.claude/hooks/lint-python.sh`
- `CLAUDE.md`, `AGENTS.md`, `.specify/memory/constitution.md` (still describe the old tools until the matching changes land)
