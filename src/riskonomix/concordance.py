"""Exact Harrell concordance with linear storage and grouped cumulative counts.

Risk-set counts use NumPy prefix sums. Work is O(N log N + N G), where G
is the number of event-time groups; no pair matrix is allocated.
The score pool can be reused while its assignment to women changes.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray


def comparable_counts(events, times) -> tuple[int, int]:
    """Count pairs and contributing events without looking at risk scores."""
    if not len(events):
        return 0, 0
    _, inverse, total = np.unique(times, return_inverse=True, return_counts=True)
    event_counts = np.bincount(inverse, weights=events).astype(np.int64)
    partners = len(events) - np.cumsum(total) + total - event_counts
    return int(np.sum(event_counts * partners)), int(event_counts[partners > 0].sum())


def tie_boundaries(
    sorted_scores: NDArray[np.float64], tolerance: float
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """Half-open rank windows using the library's actual subtraction rule.

    Searching score +/- tolerance can disagree with rounded subtraction, including
    cancellation near zero. Vectorized binary searches compare the actual
    differences. Work on distinct values to skip duplicate blocks together.
    """
    if not np.isfinite(tolerance) or tolerance < 0:
        raise ValueError("Score tie tolerance must be finite and nonnegative")
    values, starts, inverse = np.unique(
        sorted_scores, return_index=True, return_inverse=True
    )
    if not len(values):
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)
    position = np.arange(len(values))
    with np.errstate(over="ignore", invalid="ignore"):
        left, right = np.zeros(len(values), dtype=np.int64), position.copy()
        while np.any(active := left < right):
            middle = (left + right) // 2
            tied = np.abs(values[middle] - values) <= tolerance
            right = np.where(active & tied, middle, right)
            left = np.where(active & ~tied, middle + 1, left)
        low = left
        left, right = position.copy(), np.full(len(values), len(values))
        while np.any(active := left < right):
            middle = (left + right) // 2
            tied = (
                np.abs(values[np.minimum(middle, len(values) - 1)] - values)
                <= tolerance
            )
            left = np.where(active & tied, middle + 1, left)
            right = np.where(active & ~tied, middle, right)
        high = left
    boundaries = np.append(starts, len(sorted_scores))
    return boundaries[low][inverse], boundaries[high][inverse]


class ConcordancePool:
    """Reusable event-time groups and tie windows for a fixed sorted score pool."""

    def __init__(
        self,
        events: NDArray[np.bool_],
        times: NDArray[np.float64],
        sorted_scores: NDArray[np.float64],
        tolerance: float,
    ) -> None:
        self.events = events
        self.size = len(events)
        if len(times) != self.size or len(sorted_scores) != self.size:
            raise ValueError("Concordance arrays must have equal lengths")
        if not np.all(np.isfinite(times)) or not np.all(np.isfinite(sorted_scores)):
            raise ValueError("Concordance times and scores must be finite")
        if np.any(np.diff(sorted_scores) < 0):
            raise ValueError("Concordance score pool must be sorted")
        order = np.argsort(times, kind="stable")
        ordered_times = times[order]
        boundaries = np.r_[0, np.flatnonzero(np.diff(ordered_times)) + 1, self.size]
        self.groups = tuple(
            (group[~events[group]], group[events[group]])
            for start, end in zip(boundaries[:-1], boundaries[1:], strict=True)
            if len(group := order[start:end])
        )
        self.lower, self.upper = tie_boundaries(sorted_scores, tolerance)
        later = comparable = contributing = 0
        for censored, incident in reversed(self.groups):
            later += len(censored)
            comparable += len(incident) * later
            if later:
                contributing += len(incident)
            later += len(incident)
        self.n_comparable = comparable
        self.comparable_events = contributing

    def evaluate(
        self,
        ranks: NDArray[np.int64],
        weights: NDArray[np.int64] | None = None,
    ) -> tuple[float, int, int] | None:
        """Return C, comparable count, discordant count; null when undefined.

        Patient multiplicities reproduce the patient bootstrap without expanding
        duplicate rows. Events at the same time are inserted after every query
        at that time; same-time censorings are inserted before those queries.
        """
        if not self.n_comparable:
            return None
        weights = np.ones(self.size, dtype=np.int64) if weights is None else weights
        counts = np.zeros(self.size, dtype=np.int64)
        prefix = np.empty(self.size + 1, dtype=np.int64)
        prefix[0] = 0
        later = correct = tied = comparable = 0
        for censored, incident in reversed(self.groups):
            # Ranks are a permutation: equal scores still occupy separate slots.
            counts[ranks[censored]] = weights[censored]
            later += int(weights[censored].sum())
            if len(incident):
                incident_weights = weights[incident]
                total = int(incident_weights.sum())
                if total:
                    np.cumsum(counts, out=prefix[1:])
                    rank = ranks[incident]
                    below = prefix[self.lower[rank]]
                    through = prefix[self.upper[rank]]
                    # Weighted pair totals can exceed int64 even when each
                    # cumulative count fits. Preserve Python-integer arithmetic.
                    arithmetic = (
                        object if total * later > np.iinfo(np.int64).max else np.int64
                    )
                    factors = incident_weights.astype(arithmetic, copy=False)
                    correct += int(np.dot(factors, below))
                    tied += int(np.dot(factors, through - below))
                    comparable += total * later
                counts[ranks[incident]] = incident_weights
                later += total
        if not comparable:
            return None
        return (
            (correct + 0.5 * tied) / comparable,
            comparable,
            comparable - correct - tied,
        )


def concordance(
    events: NDArray[np.bool_],
    times: NDArray[np.float64],
    scores: NDArray[np.float64],
    tolerance: float,
    weights: NDArray[np.int64] | None = None,
) -> tuple[float, int, int] | None:
    order = np.argsort(scores, kind="stable")
    ranks = np.empty(len(scores), dtype=np.int64)
    ranks[order] = np.arange(len(scores))
    return ConcordancePool(events, times, scores[order], tolerance).evaluate(
        ranks, weights
    )
