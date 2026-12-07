"""Optional age/density allocation of an unchanged synthetic score pool.

Coefficients describe additional ordering assumptions, never cancer probabilities.
No scientific random draws or clinical histories are generated in this module.
"""

from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter

import numpy as np
from numpy.typing import ArrayLike, NDArray

from riskonomix.concordance import ConcordancePool
from riskonomix.config import AgeDensityAllocation, CovariateEffects
from riskonomix.prediction import AUC_ELIGIBLE, CINDEX_ELIGIBLE, Endpoint, _scores


@dataclass(frozen=True, slots=True)
class AllocationResult:
    scores: NDArray[np.float64]
    coefficient: float | None
    achieved: float | None
    success: bool
    reason: str | None
    trace: tuple[tuple[float, float], ...]
    n_eligible: int
    n_comparable: int
    comparable_events: int


def allocate_scores(
    endpoints: tuple[Endpoint, ...],
    original_scores: ArrayLike,
    ages: ArrayLike,
    densities: ArrayLike,
    noise: ArrayLike,
    settings: AgeDensityAllocation,
    *,
    generator: str,
    outcome_effects: CovariateEffects | None = None,
    target: float | None,
    tie_tolerance: float,
    initial_coefficient: float = 0.0,
    fixed_coefficient: float | None = None,
    timings: dict[str, float] | None = None,
) -> AllocationResult:
    """Allocate all eligible women; a fixed coefficient performs no fitting.

    Original arrays are never modified. Exact ordering ties use woman identity.
    A binary sample missing one class can still be permuted; its AUC is undefined.
    An undefined C-index cannot produce a successful fitted allocation.
    """
    started = perf_counter()
    n = len(endpoints)
    original = _scores(original_scores, n)
    scores = original.copy()
    if not settings.enabled and outcome_effects is None:
        scores.flags.writeable = False
        return AllocationResult(scores, None, None, True, None, (), 0, 0, 0)
    if generator not in {
        "gaussian_cindex",
        "gaussian_auc",
        "parametric_auc",
        "roc_curve",
        "empirical_scores",
    }:
        raise ValueError(f"Unsupported allocation generator: {generator}")
    age = _scores(ages, n)
    errors = _scores(noise, n)
    density = np.asarray(densities)
    if density.shape != (n,) or not np.all(np.isin(density, ["A", "B", "C", "D"])):
        raise ValueError("Allocation requires one density label A/B/C/D per woman")
    if np.any(age < 0):
        raise ValueError("Allocation ages must be nonnegative")
    ids = np.asarray([e.woman_id for e in endpoints])
    if len(np.unique(ids)) != n:
        raise ValueError("Allocation woman identities must be unique")
    effects = settings.density_effect.model_dump()
    density_effect = np.zeros(n)
    for label, value in effects.items():
        density_effect[density == label] = value
    with np.errstate(over="ignore", invalid="ignore"):
        ordering_value = (
            settings.beta_age * (age - settings.reference_age)
            + density_effect
            + settings.noise_sd * errors
        )
    if outcome_effects is not None:
        if generator not in {
            "roc_curve",
            "gaussian_auc",
            "parametric_auc",
            "empirical_scores",
        }:
            raise ValueError(
                "Outcome-specific allocation requires ROC, AUC or pooled empirical scores"
            )
        for case, equation in (
            (True, outcome_effects.case),
            (False, outcome_effects.control),
        ):
            indices = np.asarray(
                [
                    i
                    for i, e in enumerate(endpoints)
                    if e.status in AUC_ELIGIBLE and (e.status == "incident") == case
                ],
                dtype=int,
            )
            # Intercepts are constant within each ordered class and cancel exactly.
            ordering_value[indices] = (
                equation.beta_age * (age[indices] - outcome_effects.reference_age)
                + np.asarray(
                    [
                        equation.density_effects["ABCD".index(density[i])]
                        for i in indices
                    ]
                )
                + equation.residual_sd * errors[indices]
            )
    if not np.all(np.isfinite(ordering_value)):
        raise ValueError("Allocation ordering values must be finite")
    cindex = generator == "gaussian_cindex"
    eligible_statuses = CINDEX_ELIGIBLE if cindex else AUC_ELIGIBLE
    eligible = np.asarray(
        [i for i, e in enumerate(endpoints) if e.status in eligible_statuses],
        dtype=np.int64,
    )
    # Canonical input order followed by stable sorting gives a row-order invariant
    # tie rule without perturbing eta or the original numerical scores.
    eligible = eligible[np.argsort(ids[eligible], kind="stable")]
    cases = np.asarray(
        [endpoints[i].status == "incident" for i in eligible], dtype=bool
    )
    if not cindex:
        for case in (False, True):
            group = eligible[cases == case]
            assigned = group[np.argsort(ordering_value[group], kind="stable")]
            scores[assigned] = np.sort(original[group])
        count = int(cases.sum()) * int((~cases).sum())
        scores.flags.writeable = False
        if timings is not None:
            timings.update(
                allocation_seconds=perf_counter() - started, tuning_seconds=0.0
            )
        return AllocationResult(
            scores,
            None,
            None,
            True,
            None if count else "undefined_binary_auc_missing_class",
            (),
            len(eligible),
            count,
            0,
        )
    if target is None or not np.isfinite(target) or not 0 <= target <= 1:
        raise ValueError("C-index allocation requires a finite target within [0,1]")
    if fixed_coefficient is not None and (
        not np.isfinite(fixed_coefficient) or fixed_coefficient < 0
    ):
        raise ValueError("Fixed allocation coefficient must be finite and nonnegative")
    pool = np.sort(original[eligible])
    signal = np.asarray(
        [
            endpoints[i].signal if endpoints[i].status == "incident" else 0.0
            for i in eligible
        ]
    )
    values = ordering_value[eligible]
    metric = ConcordancePool(
        cases,
        np.asarray([endpoints[i].time for i in eligible]),
        pool,
        tie_tolerance,
    )
    tuning_started = perf_counter()
    ranks = np.empty(len(eligible), dtype=np.int64)
    sequence = np.arange(len(eligible))
    trace: list[tuple[float, float]] = []
    best: tuple[float, float] | None = None

    def assign(coefficient: float) -> NDArray[np.int64]:
        with np.errstate(over="ignore", invalid="ignore"):
            candidate = coefficient * signal + values
        if not np.all(np.isfinite(candidate)):
            raise ValueError(
                "Allocation time signal produces nonfinite ordering values"
            )
        order = np.argsort(candidate, kind="stable")
        ranks[order] = sequence
        return order

    def evaluate(coefficient: float) -> bool:
        nonlocal best
        assign(coefficient)
        summary = metric.evaluate(ranks)
        if summary is None:
            return False
        achieved = summary[0]
        trace.append((coefficient, achieved))
        if best is None or (abs(achieved - target), coefficient) < (
            abs(best[1] - target),
            best[0],
        ):
            best = (coefficient, achieved)
        return abs(achieved - target) <= settings.tolerance

    if fixed_coefficient is not None:
        evaluate(fixed_coefficient)
        reason = "independent_target_difference"
    else:
        low, high = settings.coefficient_lower, settings.coefficient_upper
        initial = [
            low,
            high,
            float(np.clip(initial_coefficient, low, high)),
            *np.linspace(low, high, 9).tolist(),
        ]
        matched = False
        for candidate in dict.fromkeys(initial):
            if len(trace) >= settings.max_iterations or not metric.n_comparable:
                break
            if matched := evaluate(candidate):
                break
        refinement = 0
        while (
            not matched and metric.n_comparable and len(trace) < settings.max_iterations
        ):
            points = sorted(trace)
            intervals = [
                (a, b)
                for a, b in zip(points[:-1], points[1:], strict=True)
                if a[0] < (a[0] + (b[0] - a[0]) / 2) < b[0]
            ]
            if not intervals:
                break
            refinement += 1

            def priority(interval, refinement=refinement):
                a, b = interval
                width = b[0] - a[0]
                if refinement % 4 == 0:
                    return (0, -width, a[0])
                straddles = (a[1] - target) * (b[1] - target) <= 0
                return (
                    0 if straddles else 1,
                    min(abs(a[1] - target), abs(b[1] - target)),
                    -width,
                    a[0],
                )

            a, b = min(intervals, key=priority)
            matched = evaluate(a[0] + (b[0] - a[0]) / 2)
        reason = "search_exhausted_without_target_tolerance"
    coefficient = (
        best[0]
        if best is not None
        else fixed_coefficient
        if fixed_coefficient is not None
        else settings.coefficient_lower
    )
    tuning_finished = perf_counter()
    # Materialize exactly the best measured assignment, never eta itself.
    scores[eligible[assign(coefficient)]] = pool
    scores.flags.writeable = False
    achieved = None if best is None else best[1]
    success = achieved is not None and abs(achieved - target) <= settings.tolerance
    if timings is not None:
        timings.update(
            allocation_seconds=tuning_started
            - started
            + perf_counter()
            - tuning_finished,
            tuning_seconds=tuning_finished - tuning_started,
        )
    return AllocationResult(
        scores,
        coefficient,
        achieved,
        success,
        None
        if success
        else reason
        if achieved is not None
        else "undefined_metric_no_comparable_pairs",
        tuple(trace),
        len(eligible),
        metric.n_comparable,
        metric.comparable_events,
    )
