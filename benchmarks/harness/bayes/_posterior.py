"""Result dataclasses and closed-form posteriors for the Bayesian comparison layer.

Each scenario total is treated as a draw from ``Normal(mu, sigma**2)`` where ``sigma`` is the calibrated run-to-run
noise floor (pinned on every baseline). With a flat prior on the mean, the posterior over a scenario's true mean is
``Normal(observed_mean, sigma**2 / iterations)``, so the delta between the current and baseline means is itself
Normal. This works from a single current iteration because the baseline supplies the noise scale. Per-element
pass-probabilities use a uniform ``Beta(1, 1)`` prior plus YES/NO judge votes: ``Beta(1 + yes, 1 + no)``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

# Resolution of the per-element Beta-Binomial: judge votes (k_yes / n_votes)
# carry far more trials than iteration pass-counts, so a wider panel tightens
# the posterior without any extra engine run.
Resolution = Literal["judges", "iterations", "none"]


@dataclass(frozen=True)
class Sample:
    """One side's total-score summary: an observed mean over N iterations."""

    mean: float
    iterations: int


@dataclass(frozen=True)
class BetaParams:
    """Beta posterior shape parameters for one element's pass-probability."""

    alpha: float
    beta: float


@dataclass(frozen=True)
class VoteCounts:
    """One side's per-element tallies: judge YES/total and iteration passes/total."""

    yes: int
    votes: int
    passes: int
    iterations: int


@dataclass(frozen=True)
class DeltaPosterior:
    """Posterior over a score delta (current minus baseline).

    ``p_regression`` / ``p_improvement`` are the posterior masses below
    ``-rope`` and above ``+rope``; ``p_equivalent`` is the mass inside the
    region of practical equivalence. The three sum to 1.
    """

    delta_mean: float
    delta_stdev: float
    p_regression: float
    p_improvement: float
    p_equivalent: float
    ci_low: float
    ci_high: float
    rope: float


@dataclass(frozen=True)
class ElementInferiority:
    """Per-element posterior that the current pass-probability moved.

    ``p_regression`` is ``P(theta_current < theta_baseline)`` under independent
    Beta posteriors; ``p_improvement`` is its complement. ``resolution`` records
    whether judge votes or iteration pass-counts fed the Beta parameters.
    """

    element_id: str
    label: str
    p_regression: float
    p_improvement: float
    baseline_rate: float
    current_rate: float
    resolution: Resolution


@dataclass(frozen=True)
class ScenarioVerdict:
    """Bayesian verdict for one scenario: the total delta plus element drill-down."""

    scenario_id: str
    total: DeltaPosterior
    elements: list[ElementInferiority]


@dataclass(frozen=True)
class PortfolioVerdict:
    """Pooled verdict across every compared scenario — the systematic-bias signal."""

    total: DeltaPosterior
    scenario_count: int


_SQRT2 = math.sqrt(2)
_CI_Z_SCORE = 1.959963984540054  # two-sided 95% normal quantile


def normal_cdf(point: float, mean: float, stdev: float) -> float:
    """Return ``P(X <= point)`` for ``X ~ Normal(mean, stdev**2)``.

    A zero (or negative) ``stdev`` collapses to a step function at ``mean``.
    """
    if stdev <= 0:
        return float(point >= mean)
    z_score = (point - mean) / (stdev * _SQRT2)
    return 0.5 * (1 + math.erf(z_score))


def _delta_stdev(noise_floor_stdev: float, baseline: Sample, current: Sample) -> float:
    """Standard error of the (current - baseline) mean under the shared noise floor."""
    if noise_floor_stdev <= 0:
        return float(0)
    if baseline.iterations <= 0 or current.iterations <= 0:
        return float(0)
    inverse_iters = 1 / baseline.iterations + 1 / current.iterations
    variance = noise_floor_stdev**2 * inverse_iters
    return math.sqrt(variance)


def _posterior_from_moments(delta_mean: float, delta_stdev: float, rope: float) -> DeltaPosterior:
    """Assemble a :class:`DeltaPosterior` from a Normal delta and a ROPE."""
    p_regression = normal_cdf(-rope, delta_mean, delta_stdev)
    p_improvement = 1 - normal_cdf(rope, delta_mean, delta_stdev)
    return DeltaPosterior(
        delta_mean=delta_mean,
        delta_stdev=delta_stdev,
        p_regression=p_regression,
        p_improvement=p_improvement,
        p_equivalent=max(float(0), 1 - p_regression - p_improvement),
        ci_low=delta_mean - _CI_Z_SCORE * delta_stdev,
        ci_high=delta_mean + _CI_Z_SCORE * delta_stdev,
        rope=rope,
    )


def scenario_delta_posterior(
    baseline: Sample,
    current: Sample,
    *,
    noise_floor_stdev: float,
    rope: float,
) -> DeltaPosterior:
    """Posterior over ``current.mean - baseline.mean`` under the shared noise floor."""
    delta_mean = current.mean - baseline.mean
    delta_stdev = _delta_stdev(noise_floor_stdev, baseline, current)
    return _posterior_from_moments(delta_mean, delta_stdev, rope)


def pool_deltas(deltas: list[DeltaPosterior], *, rope: float) -> DeltaPosterior:
    """Sum independent scenario deltas into one portfolio posterior.

    The summed delta is the expected total score change across the whole suite;
    its mass below ``-rope`` is the probability the change systematically lowered
    scores — the signal no single noisy scenario can show on its own.
    """
    delta_mean = math.fsum(delta.delta_mean for delta in deltas)
    delta_variance = math.fsum(delta.delta_stdev**2 for delta in deltas)
    return _posterior_from_moments(delta_mean, math.sqrt(delta_variance), rope)


def beta_from(yes: int, total: int) -> BetaParams:
    """Beta posterior from a uniform prior plus ``yes`` successes in ``total`` trials."""
    return BetaParams(alpha=1 + yes, beta=1 + (total - yes))


def mean_rate(dist: BetaParams) -> float:
    """Posterior mean pass-probability of a Beta(alpha, beta)."""
    return dist.alpha / (dist.alpha + dist.beta)
