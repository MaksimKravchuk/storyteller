"""Core data types shared across the benchmark harness.

Plain dataclasses with constructor validation only; no IO, scoring logic, or LLM calls. Covers the per-turn capture
record, scored elements, scenario definitions, judge/score/report shapes, and cross-iteration aggregates.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Literal

if TYPE_CHECKING:
    from cast.schemas.turn_outputs import TurnOutputs
    from models.game_state import GameState
    from timeline.event import GameEvent


@dataclass(frozen=True)
class CapturedTurn:
    """Everything recorded for a single scenario turn."""

    index: int
    player_action: str
    narration: str
    turn_outputs: "TurnOutputs"
    duration_ms: int


ElementKind = Literal["deterministic", "evidence_llm"]
KIND_DETERMINISTIC: ElementKind = "deterministic"
KIND_EVIDENCE_LLM: ElementKind = "evidence_llm"


@dataclass(frozen=True)
class EvidencePromptSpec:
    """Yes/no-with-quote prompt for one evidence-LLM element."""

    scenario_brief: str
    question: str
    evidence_turn: int | None = None


@dataclass(frozen=True)
class DeterministicResult:
    """Outcome of a deterministic predicate evaluation."""

    awarded: int
    reason: str
    evidence_quote: str | None = None

    def __post_init__(self) -> None:
        if self.awarded < 0:
            raise ValueError("DeterministicResult.awarded must be non-negative, got {0}".format(self.awarded))


DeterministicCheck = Callable[["list[CapturedTurn]", "list[GameState]"], DeterministicResult]


@dataclass(frozen=True)
class Element:
    """One scored item inside a scenario."""

    id: str
    label: str
    base_value: int
    kind: ElementKind
    check: DeterministicCheck | EvidencePromptSpec

    def __post_init__(self) -> None:
        if self.base_value <= 0:
            raise ValueError("Element {0!r} base_value must be positive, got {1}".format(self.id, self.base_value))
        if self.kind == KIND_DETERMINISTIC and not callable(self.check):
            raise TypeError("Deterministic element {0!r} must provide a callable check".format(self.id))
        if self.kind == KIND_EVIDENCE_LLM and not isinstance(self.check, EvidencePromptSpec):
            raise TypeError("Evidence-LLM element {0!r} must provide an EvidencePromptSpec".format(self.id))


@dataclass(frozen=True)
class ScriptTurn:
    """One scripted player action, with an optional human-readable note."""

    player_action: str
    note: str = ""


@dataclass(frozen=True)
class Scenario:
    """A complete benchmark scenario."""

    id: str
    label: str
    build_state: Callable[[], "ScenarioState"]
    script: Sequence[ScriptTurn]
    elements: Sequence[Element]

    def __post_init__(self) -> None:
        if not self.script:
            raise ValueError("Scenario {0!r} must declare at least one script turn".format(self.id))
        if not self.elements:
            raise ValueError("Scenario {0!r} must declare at least one element".format(self.id))
        ids = [element.id for element in self.elements]
        if len(set(ids)) != len(ids):
            raise ValueError("Scenario {0!r} has duplicate element ids: {1}".format(self.id, ids))


@dataclass
class ScenarioState:
    """Seed state the harness restores via ``GameEngine.restore_session``."""

    game_state: "GameState"
    events: list["GameEvent"] = field(default_factory=list)


JudgeVerdict = Literal["YES", "NO", "ERROR"]
MajorityVerdict = Literal["YES", "NO", "SPLIT", "PANEL_COLLAPSED"]


@dataclass(frozen=True)
class JudgeVote:
    """One judge's verdict on one evidence-LLM element."""

    model_id: str
    provider: str
    verdict: JudgeVerdict
    reasoning: str
    quote: str
    quote_verified: bool
    latency_ms: int
    error: str | None = None


@dataclass(frozen=True)
class ElementScore:
    """Per-element scoring result, union-shaped across the two kinds."""

    element_id: str
    label: str
    kind: ElementKind
    base_value: int
    awarded: int
    reason: str | None = None
    evidence_quote: str | None = None
    votes: list[JudgeVote] = field(default_factory=list)
    k_yes: int = 0
    n_total: int = 0
    majority_verdict: MajorityVerdict | None = None


@dataclass(frozen=True)
class PanelMember:
    """One model assigned to the judge panel for a run."""

    provider: str
    model_id: str


@dataclass(frozen=True)
class SkippedCandidate:
    """A roster entry that did not make it onto the panel, with reason."""

    alias: str
    provider: str
    model_id: str
    reason: str


@dataclass(frozen=True)
class ScenarioReport:
    """End-to-end result of one scenario iteration."""

    scenario_id: str
    scenario_label: str
    iteration: int
    total_base: int
    total_awarded: int
    element_scores: list[ElementScore]
    captured_turns: list[CapturedTurn]
    panel: list[PanelMember]
    skipped_panel_candidates: list[SkippedCandidate]
    engine_git_sha: str
    engine_models: dict[str, str]
    started_at: str
    duration_seconds: float
    reliability_counts: dict[str, dict[str, int]] = field(default_factory=dict)


@dataclass(frozen=True)
class ElementPassRate:
    """Per-element pass rate across N iterations of one scenario.

    ``k_yes`` / ``n_votes`` carry the summed judge tally for evidence-LLM
    elements (0 for deterministic ones). They give the Bayesian layer
    judge-level resolution — a wider panel tightens the per-element posterior
    without another engine iteration — while ``passes`` / ``iterations`` remain
    the coarse fallback for baselines pinned before tallies were retained.
    """

    element_id: str
    label: str
    base_value: int
    passes: int
    iterations: int
    k_yes: int = 0
    n_votes: int = 0


@dataclass(frozen=True)
class ScenarioAggregate:
    """Mean + [min, max] totals and per-element pass rates over N iterations."""

    scenario_id: str
    scenario_label: str
    iterations: int
    total_base: int
    mean_awarded: float
    min_awarded: int
    max_awarded: int
    element_pass_rates: list[ElementPassRate]
    iteration_totals: list[int]
    stdev_awarded: float


@dataclass(frozen=True)
class PinnedBaseline:
    """Pinned per-scenario baseline plus reproducibility metadata.

    ``aggregate`` is the canonical aggregate the new run is compared against.
    ``noise_floor_stdev`` is the calibrated stdev used by the ratchet predicate;
    it is intentionally separate from ``aggregate.stdev_awarded`` (which is the
    current run's descriptive stdev) — see ADR-0002.
    """

    aggregate: ScenarioAggregate
    baselined_at: str
    engine_git_sha: str
    engine_models: dict[str, str]
    iterations: int
    noise_floor_stdev: float
