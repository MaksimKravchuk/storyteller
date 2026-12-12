---
type: Component
title: Prompts
description: Composable prompt templates and localized prompt sections consumed by cast agents.
resource: prompts/
tags: [prompts, localization, agents]
---

# Directory Instructions

Root `AGENTS.md` and `CLAUDE.md` remain authoritative. This file adds local
context for `prompts/`.

# Boundary

`prompts/` owns prompt templates, prompt sections, required variables, and
locale-specific prompt text. It must not build context values, read game
state, or call LLMs; the consuming performer in [cast](/cast/AGENTS.md) does.

# Contents

- `base_template.py` — `PromptSection` (`name`, `template`, `required_vars`
  inferred from `{placeholders}` unless passed explicitly) and
  `PromptTemplate`, which silently skips sections with missing vars.
- `locales.py` — `Locale` enum, `resolve_locale` (aliases, English
  fallback) and `make_locale_lookup`.
- `en/<agent>.md` and `ru/<agent>.md` — all prompt text, one file per agent
  and locale (`actor`, `anachronism_classifier`, `chronicler`, `data_miner`,
  `director`, `item_generator`, `narrator`, `npc_generator`,
  `scene_builder`, `world_reactor`). No prompt prose lives in `.py` files.
- `loader.py` — `load_prompts(agent, lang)` parses one `.md` file into a
  `PromptFile` with `template(*blocks)`, `text(block)` and `texts(block)`.
- One facade module per agent (`actor_prompts.py`, `anachronism_classifier.py`,
  `chronicler_prompts.py`, `data_miner_prompts.py`, `director_prompts.py`,
  `item_generator_prompts.py`, `narrator_prompts.py`,
  `npc_generator_prompts.py`, `scene_builder_prompts.py`,
  `world_reactor_prompts.py`) that loads both
  locales and exports the `*` / `*_RU` constants and the `get_*_prompts`
  bundle lookup.

# Local Rules

- Prompt-variable changes require consumer-side tests.
- Every rendered prompt is pinned by `tests/prompts/test_render_golden.py`;
  after an intentional text change regenerate with
  `uv run python -m tests.prompts._render_snapshot` and review the diff.
- Keep EN/RU locale pairs aligned when editing localized prompt behavior.
- Coordinate response shape assumptions with [cast schemas](/cast/schemas/AGENTS.md).
- Narrative-affecting prompt changes may require approved benchmark evidence.
- Touching a `PromptSection` or `required_vars` is a feature-factory
  escalation trigger (root `CLAUDE.md`).

# Patterns

- `.md` format: `# block` names a bundle field (`# system`, `# narrate`); a
  block's `## section` headings make it a template, a block without them is
  plain text. A section body runs to the next heading, verbatim apart from
  the surrounding blank lines, so leading indentation survives
  (`goal_outcome` in `en/actor.md`). A line starting with `# ` or `## `
  inside a body would be read as a heading.
- `required_vars` are inferred from `{placeholders}`; pin them only to gate on
  a var the text does not interpolate or to fix an order, as
  `## task [player_action, raw_material, scene_type]` in `en/narrator.md`.
- Actor templates are composed from blocks: `template("shared",
  "system_dialogue")` in `actor_prompts.py`.
- The facade exposes a frozen bundle dataclass via `make_locale_lookup`
  (`get_narrator_prompts` in `narrator_prompts.py`). New locales add a
  `<lang>/` directory and plug in there.
- The Russian file keeps identical block and section names, order and
  `required_vars`; only the text changes (`ru/narrator.md`).
- Optional context is its own section whose `required_vars` gate it, e.g.
  `wait_context` and `turn_intent` in `NARRATOR_NARRATE`.
- JSON examples inside templates escape braces as `{{ }}` because rendering
  is `str.format` (`SCENE_BUILDER_GENERATE`).
- RU text keeps enum literals and JSON keys in English so schemas still
  parse (`tests/test_prompt_localization.py`, NPCGenerator catalog test).

# Anti-patterns

- Adding or renaming a var in one locale only; the other locale silently
  drops the section. Guarded by `_assert_section_parity` in
  `tests/test_prompt_localization.py`.
- Adding a section var without wiring it in the performer's `set_context`;
  supplier tests pass but the prompt never shows it (the
  `known_names_for_player` regression). Guarded by
  `tests/prompts/test_consumer_seam_contract.py`
  (`docs/decisions/0002-prompt-consumer-seam-contract-tests.md`).
- Adding a `render_strict` or raising on missing vars; ADR-0002 keeps
  silent-skip semantics on purpose.
- Hardcoding English action verbs for player input; Russian is the primary
  play language (`docs/decisions/0010-language-neutral-player-action-contract.md`).

# Related

- [Cast](/cast/AGENTS.md)
- [LLM](/llm/AGENTS.md)
- [Prompt tests](/tests/prompts/AGENTS.md)
