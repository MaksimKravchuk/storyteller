"""Assemble Bayesian verdicts from aggregate dicts (baseline vs current).

Per-element drill-down compares two Beta posteriors by ``P(theta_current < theta_baseline)`` — a graded regression
probability that sharpens as the judge panel widens, with no extra engine iteration. Judge votes are preferred;
iteration pass-counts are the fallback for baselines pinned before tallies were retained. The probability is a
deterministic trapezoid quadrature of ``f_baseline * F_current`` over a uniform grid — pure stdlib, no
special-function library. ``alpha`` and ``beta`` are always ``>= 1`` (uniform prior plus non-negative counts), so the
density is finite on the closed interval.
"""

from __future__ import annotations

import math
import operator

from benchmarks.harness.bayes import _posterior as posterior

_GRID_STEPS = 1000


def _log_beta_norm(dist: posterior.BetaParams) -> float:
    """Log of ``1 / B(alpha, beta)`` — the Beta density's normalising constant."""
    total = math.lgamma(dist.alpha + dist.beta)
    return total - math.lgamma(dist.alpha) - math.lgamma(dist.beta)


def _beta_pdf(point: float, dist: posterior.BetaParams) -> float:
    """Beta density at ``point`` in [0, 1]; closed endpoints handled explicitly."""
    log_norm = _log_beta_norm(dist)
    if point <= 0:
        return math.exp(log_norm) if dist.alpha == 1 else float(0)
    if point >= 1:
        return math.exp(log_norm) if dist.beta == 1 else float(0)
    left = (dist.alpha - 1) * math.log(point)
    right = (dist.beta - 1) * math.log1p(-point)
    return math.exp(log_norm + left + right)


def _densities(dist: posterior.BetaParams, step: float) -> list[float]:
    """Beta density sampled on the closed ``[0, 1]`` grid."""
    return [_beta_pdf(index * step, dist) for index in range(_GRID_STEPS + 1)]


def _cumulative_trapezoid(series: list[float], step: float) -> list[float]:
    """Running trapezoid integral of ``series`` — the discretised CDF."""
    running = float(0)
    cumulative = [running]
    for left, right in zip(series, series[1:]):
        running += 0.5 * (left + right) * step
        cumulative.append(running)
    return cumulative


def _trapezoid(series: list[float], step: float) -> float:
    """Composite trapezoid integral of ``series`` over the grid."""
    ends = 0.5 * (series[0] + series[-1])
    return step * (ends + math.fsum(series[1:-1]))


def prob_below(baseline: posterior.BetaParams, current: posterior.BetaParams) -> float:
    """``P(theta_current < theta_baseline)`` = integral of ``f_base * F_current``."""
    step = 1.0 / _GRID_STEPS
    base_density = _densities(baseline, step)
    current_cdf = _cumulative_trapezoid(_densities(current, step), step)
    products = list(map(operator.mul, base_density, current_cdf))
    integral = _trapezoid(products, step)
    return min(max(integral, float(0)), float(1))


def _resolution(
    baseline: posterior.VoteCounts, current: posterior.VoteCounts
) -> tuple[posterior.BetaParams, posterior.BetaParams, posterior.Resolution]:
    """Prefer judge votes; fall back to iteration pass-counts; else a flat prior."""
    if baseline.votes > 0 and current.votes > 0:
        baseline_beta = posterior.beta_from(baseline.yes, baseline.votes)
        current_beta = posterior.beta_from(current.yes, current.votes)
        return baseline_beta, current_beta, "judges"
    if baseline.iterations > 0 and current.iterations > 0:
        baseline_beta = posterior.beta_from(baseline.passes, baseline.iterations)
        current_beta = posterior.beta_from(current.passes, current.iterations)
        return baseline_beta, current_beta, "iterations"
    flat = posterior.BetaParams(alpha=1, beta=1)
    return flat, flat, "none"


def element_inferiority(
    element_id: str,
    label: str,
    baseline: posterior.VoteCounts,
    current: posterior.VoteCounts,
) -> posterior.ElementInferiority:
    """Build the per-element Beta-Binomial verdict at the best available resolution."""
    baseline_params, current_params, resolution = _resolution(baseline, current)
    p_regression = prob_below(baseline_params, current_params)
    return posterior.ElementInferiority(
        element_id=element_id,
        label=label,
        p_regression=p_regression,
        p_improvement=1 - p_regression,
        baseline_rate=posterior.mean_rate(baseline_params),
        current_rate=posterior.mean_rate(current_params),
        resolution=resolution,
    )


DEFAULT_ROPE = 0.5  # score-points of practical equivalence on a scenario total
_KEY_ITERATIONS = "iterations"


def _counts(rate: dict) -> posterior.VoteCounts:
    """Build per-element tallies from a pass-rate dict (judge votes + pass-counts)."""
    return posterior.VoteCounts(
        yes=rate.get("k_yes", 0),
        votes=rate.get("n_votes", 0),
        passes=rate["passes"],
        iterations=rate[_KEY_ITERATIONS],
    )


def _sample(aggregate: dict) -> posterior.Sample:
    """Build a total-score sample from an aggregate dict."""
    return posterior.Sample(mean=aggregate["mean_awarded"], iterations=aggregate[_KEY_ITERATIONS])


def _element_verdict(baseline_rate: dict, current_rate: dict) -> posterior.ElementInferiority:
    """Build one element verdict from baseline + current pass-rate dicts."""
    return element_inferiority(
        current_rate["element_id"],
        current_rate["label"],
        _counts(baseline_rate),
        _counts(current_rate),
    )


def _element_verdicts(baseline: dict, current: dict) -> list[posterior.ElementInferiority]:
    """Match elements by id and build a verdict for each shared element."""
    baseline_index = {rate["element_id"]: rate for rate in baseline.get("element_pass_rates", [])}
    verdicts: list[posterior.ElementInferiority] = []
    for current_rate in current.get("element_pass_rates", []):
        baseline_rate = baseline_index.get(current_rate["element_id"])
        if baseline_rate is not None:
            verdicts.append(_element_verdict(baseline_rate, current_rate))
    return verdicts


def verdict_for_scenario(
    baseline: dict,
    current: dict,
    *,
    noise_floor_stdev: float,
    rope: float = DEFAULT_ROPE,
) -> posterior.ScenarioVerdict:
    """Bayesian verdict for one scenario: total-score delta plus element drill-down."""
    total = posterior.scenario_delta_posterior(
        _sample(baseline),
        _sample(current),
        noise_floor_stdev=noise_floor_stdev,
        rope=rope,
    )
    return posterior.ScenarioVerdict(
        scenario_id=current["scenario_id"],
        total=total,
        elements=_element_verdicts(baseline, current),
    )


def portfolio_verdict(
    scenarios: list[posterior.ScenarioVerdict], *, rope: float = DEFAULT_ROPE
) -> posterior.PortfolioVerdict:
    """Pool every scenario's total delta into one systematic-bias posterior."""
    pooled = posterior.pool_deltas([scenario.total for scenario in scenarios], rope=rope)
    return posterior.PortfolioVerdict(total=pooled, scenario_count=len(scenarios))
