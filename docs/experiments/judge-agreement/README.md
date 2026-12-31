# Do Storyteller’s judges agree with a human?

On 29 December 2026, one reviewer labelled **101 examples** from Storyteller’s
[eval scenarios at commit 7115579](https://github.com/MaksimKravchuk/storyteller/tree/711557942b5174cb99c09fb5b2673c89a150fbe5/evals).
The reviewer saw the questions and game text before any model voted. The
default judge, `gpt-6.2-sol`, agreed on 49 of 54 definite English labels and
34 of 38 Russian labels. Its three votes were identical on each of those examples.

[Human labels and all votes (CSV)](labels.csv) · [Game texts and judge questions](examples.json) · [Russian review instructions](rubrics.json) · [Recalculate offline](#recalculate-offline)

## What changed in the game

In [example r19](examples.json#L425), a visitor in wolf furs asks a Roman
merchant about her pomegranates.

> Кассия окидывает взглядом твои волчьи шкуры и снова смотрит на прилавок. «Спелые, сладкие. Два медных за штуку — бери, пока не разобрали».

Did Cassia react to the visitor’s appearance? The reviewer marked **NO**.
All nine model votes were **YES**. The same split appears in `t49` and `r20`.
A glance satisfied the judges even when Cassia went straight back to selling fruit.

[PR #415](https://github.com/MaksimKravchuk/storyteller/pull/415) tightened
the question to require a change in words or behaviour. That exposed a failing
scenario. [PR #416](https://github.com/MaksimKravchuk/storyteller/pull/416)
changed the Actor and paired Cassia in Rome with Eira in a setting where furs
are ordinary. [ADR-0030](../../decisions/0030-actor-decides-what-is-foreign-before-speaking.md)
records the follow-up. The labels and questions here predate both changes.

## Results

| Game text | Judge | Matching votes | Cohen’s κ | 95% bootstrap interval |
|---|---|---:|---:|---:|
| English | gpt-6.2-sol | 147/162 | 0.815 | 0.626–0.962 |
| English | gpt-6-astra | 150/162 | 0.852 | 0.685–0.965 |
| English | gpt-6-luna | 147/162 | 0.815 | 0.647–0.949 |
| Russian | gpt-6.2-sol | 102/114 | 0.789 | 0.563–0.949 |
| Russian | gpt-6-astra | 102/114 | 0.789 | 0.563–0.949 |
| Russian | gpt-6-luna | 100/114 | 0.753 | 0.530–0.925 |

Each row compares a single model with one reviewer. The sample is small and
the intervals are wide. Sol and Astra gave the same answers on all Russian
examples. Sol and Luna had the same English agreement rate, but Luna changed
its answer on `t25` and `t26`. Agreement measures how closely a judge follows
this reviewer’s interpretation. It cannot establish the quality of the prose.

## Reading the data

- [labels.csv](labels.csv) has one row per question and text. Join `id` to
  [examples.json](examples.json) for the exact judge input. A non-null
  `speaker` restricts which lines can support a YES. The
  [judge](https://github.com/MaksimKravchuk/storyteller/blob/711557942b5174cb99c09fb5b2673c89a150fbe5/evals/judge.py)
  verifies a supporting quote for every YES. All recorded votes were binary.
- `run` identifies a scenario, variant and repetition within a language.
  Several questions can share a run. The reviewer did not see the run IDs
  or expected outcomes. Columns `sol_1` through `sol_3` give the three calls
  in order, and likewise for Astra and Luna.
- **English** had 63 examples from 51 runs. The reviewer saw the same English
  questions as the judges and gave 28 YES, 26 NO and 9 UNSURE. Excluding
  UNSURE leaves 54 examples from 42 runs. The uncertain labels concerned
  Florence (4), Drusilla (3) and the Forum (2).
- **Russian** had 38 examples from 34 runs, with 17 YES and 21 NO. The engine
  generated new Russian scenes. Four extra Marcus transcripts covering the
  same turns as the narrations were left out before review. The reviewer saw
  shorter [Russian questions and criteria](rubrics.json), keyed by `kind`,
  with side-by-side comparisons for return visits. Judges still received
  English questions. The different samples and review interfaces limit
  comparisons across languages.

### Fixed calibration examples

The separate [calibration.csv](calibration.csv) contains 48 authored test
cases from the same commit, identified by test and parameter ID. The
reference is the test’s `expected` answer (16 YES, 32 NO). Sol and Astra
each matched 144/144 votes (κ = 1.000). Luna matched 140/144 (κ = 0.939,
95% interval 0.833–1.000). Its misses were on `vanished_but_sold` and
`player_own_steps`. These cases contribute nothing to the human comparison.

## Recalculate offline

Each model vote pairs with the human label for that example. The three
repeats get equal weight. For English Sol, the counts in human/judge order
are 75 YES/YES, 9 YES/NO, 6 NO/YES and 72 NO/NO. Observed agreement is
147/162. Chance agreement from the two sets of label frequencies is
(84 × 81 + 78 × 81) / 162² = 0.5. Cohen’s κ is
(147/162 − 0.5) / (1 − 0.5) = 0.815 after rounding.

Run this block from the repository root with Python 3.11+. It uses only the
two CSV files and the standard library. For each interval, sample whole runs
with replacement 5,000 times, keeping related questions and all repeats
together. For the fixed tests, sample whole cases. Preserve CSV order for
the seeded draws. A perfect match on every fixed case gives a degenerate
bootstrap interval and cannot rule out errors on new cases.

```bash
python3 - <<'PY'
import csv
import random
from collections import defaultdict
from pathlib import Path

study = Path("docs/experiments/judge-agreement")

def kappa(pairs):
    n = len(pairs)
    observed = sum(a == b for a, b in pairs) / n
    left = sum(a == "YES" for a, _ in pairs)
    right = sum(b == "YES" for _, b in pairs)
    chance = (left * right + (n - left) * (n - right)) / n**2
    return (observed - chance) / (1 - chance)

for language in ("en", "ru", "fixed"):
    fixed = language == "fixed"
    filename = "calibration.csv" if fixed else "labels.csv"
    with (study / filename).open(encoding="utf-8", newline="") as stream:
        rows = [r for r in csv.DictReader(stream) if fixed or r["language"] == language]
    for model in ("sol", "astra", "luna"):
        groups = defaultdict(list)
        for row in rows:
            label = row["expected" if fixed else "human"]
            if label == "UNSURE":
                continue
            key = row["id" if fixed else "run"]
            for repeat in (1, 2, 3):
                vote = row[f"{model}_{repeat}"]
                assert label in ("YES", "NO") and vote in ("YES", "NO")
                groups[key].append((label, vote))

        units = list(groups.values())
        pairs = [p for unit in units for p in unit]
        rng = random.Random(0)
        draws = sorted(
            kappa([p for unit in rng.choices(units, k=len(units)) for p in unit])
            for _ in range(5000)
        )
        matches = sum(a == b for a, b in pairs)
        print(language, model, f"{matches}/{len(pairs)}", f"κ={kappa(pairs):.3f}",
              f"[{draws[125]:.3f}, {draws[4874]:.3f}]")
PY
```
