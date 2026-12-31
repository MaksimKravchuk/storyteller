---
type: Decision
title: "The Actor decides what looks foreign before it speaks, and a glance is not a reaction"
status: stable
governs:
  - cast/schemas/actor_reply.py
  - cast/director/dialogue.py
  - prompts/en/actor.md
  - prompts/ru/actor.md
  - evals/test_player_appearance.py
  - tests/test_eval_player_appearance.py
---

# ADR-0030: The Actor decides what looks foreign before it speaks, and a glance is not a reaction

Date: 2026-12-29
Status: Accepted
Decision owner: Max (set the criterion and approved the demo on 2026-12-29)
Related: PR #404, PR #415, PR #412, ADR-0002 (consumer-seam tests), ADR-0008, ADR-0027, ADR-0029

## Context

A visitor in wolf furs greets Cassia, a fruit seller in the Roman Forum. She
glanced at the furs and quoted a price, exactly as she does with a Roman. The
Actor prompt allowed this: it asked for a brief reaction "in a gesture or words".

In the [blind review](../experiments/judge-agreement/), Max marked a glance
as insufficient in cases `t49`, `r19` and `r20`. All three judges counted it.
Max clarified that her words or behaviour have to change.
PR #415 taught the eval judge that rule, which left
`foreign_furs` failing on purpose until the engine was fixed.

There was a second gap. Creating a character moves clothes out of
`player.appearance` into worn inventory items (ADR-0029). The Actor's "Player
appearance" line then described only the body, and the clothes reached it only
in the system prompt's general list of observations.

## Decision

1. `ActorEnvelope` gets an optional first field, `out_of_place`: what people of
   this place would find foreign in the player's looks or clothing, or null.
   Structured output is generated in field order, so the Actor settles this
   before it writes `narration`.
2. When the field is set, the NPC's spoken words must mention it, in the NPC's
   own manner. Silently looking the player over is not enough. When it is null,
   the NPC says nothing about the player's looks.
3. It is null when the player looks local, when the NPC has already remarked on
   their looks, and while the NPC is being attacked or threatened.
4. The dialogue request lists visible worn items as "Player is wearing", next to
   "Player appearance". Concealed and stored items are left out, and an
   anachronistic item is described only by its visible evidence.
5. Nothing reads `out_of_place`. It is not stored, narrated or shown.

This covers replies to a player who addresses the NPC. Autonomous NPC turns use
a different prompt section and are unchanged.

## Rationale

Prompt wording alone traded one error for another. Paid runs on 2026-12-29 used
`gpt-6-luna` as the engine and `gpt-6.2-sol` as the judge, in English and
Russian, at an estimated $0.83 in total. The counts add both languages together:

| Variant | Cassia reacts to furs (want all) | Eira remarks on furs (want none) |
|---|---|---|
| Old prompt | 3/24 | not run |
| Wording only, 1st | 3/24 | not run |
| Wording only, 2nd | 18/24 | 3/6 |
| Wording only, 3rd | 23/24 | 6/8 |
| Wording only, 4th | 10/24 | 5/12 |
| `out_of_place` field | 19/24 | 1/8 |
| Field, plus the "Player is wearing" line | 23/24 | 0/8 |
| Same, final wording of the "already remarked" rule | 15/16 | 0/8 |

The counts come from the saved run output, which is not in the repo. **Inferred:**
which change each variant contained is reconstructed from that output and from
file edit times, because the intermediate prompts were not kept.

Eira lives in a Norse fishing settlement in winter, where furs are ordinary. The
wording that made Cassia react also made Eira remark on the visitor's build and
hair. Only the variants with the field handled both.

With clothes stored as worn items, Cassia reacted in 7 of 12 runs before the
"Player is wearing" line and 11 of 12 after it. **Inferred:** the line caused
this. The prompt text may also have changed between those two runs.

In the last full run Cassia never remarked on an ordinary Roman (0/16), and in
all 8 fights the field stayed null.

## Alternatives considered

- **Stronger wording without a new field.** Rejected on the runs above.
- **A separate classifier call that tells the Actor what is odd.** Not tried.
  ADR-0029 removed the per-turn anachronism classifier and warns against feeding
  observers a universal strangeness score. Here each NPC judges for itself, from
  its own place and era, with no extra request.
- **Accept a glance and relax the eval.** Rejected by Max.

## Consequences

- NPCs in dialogue now notice foreign looks aloud, usually once.
- Every dialogue reply carries one more short field.
- **Repeats still happen.** After the final wording change, Cassia repeated the
  remark on the player's second question in 3 of 8 English runs and 0 of 8
  Russian ones.
- **The NPC can miss a foreign look.** Eira never remarked on a visitor in a
  Roman tunic and sandals (0/8). The positive result rests on one NPC and one
  outfit.
- **A restored session may repeat the remark.** The Actor's conversation is held
  in memory and starts empty after a reload. This was not tested.

Max's criterion accepts changed words or behaviour, and the eval question still
counts a wordless recoil. The prompt is stricter and always asks for spoken
words. Max was told this before he approved the change.

## Verification

- `tests/test_eval_player_appearance.py` checks, in both languages, that the rule
  and the visible worn items reach the Actor's request, that a concealed item
  does not, and that `out_of_place` precedes `narration` in the schema. The
  worn-item check was seen failing before the fix.
- `evals/test_player_appearance.py` sends the same visitor in wolf furs to Cassia
  and to Eira. Cassia must react and Eira must not. Max chose this pair on
  2026-12-29. It costs money and needs his approval.
- The final wording was run live on furs, an ordinary Roman, Eira and the
  two-question scenario. The fight counts come from the wording just before it.
- On the final wording every eval in which an NPC speaks passed once: player
  appearance, both combat evals, both memory evals and both autonomy evals.

## Future-agent guardrails

- Keep `out_of_place` first in `ActorEnvelope` and first in both prompts. After
  `narration` it could no longer shape the reply.
- Do not show, store or pass on `out_of_place`. It is one NPC's private judgement,
  not a fact about the player.
- Change `prompts/en/actor.md` and `prompts/ru/actor.md` together.
- When tuning this rule, test an NPC for whom the look is ordinary as well as one
  for whom it is foreign. Checking Cassia alone hides false remarks.
- Do not loosen `APPEARANCE_QUESTION` to make the eval pass. The glance rule is
  Max's decision.
