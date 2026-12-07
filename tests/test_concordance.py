"""Exact comparable-pair contracts for grouped NumPy concordance."""

import numpy as np
import pytest
from concordance_oracle import reference_concordance

from riskonomix.concordance import ConcordancePool, concordance


def expected(events, times, scores, tolerance, weights=None):
    if weights is not None:
        indices = np.repeat(np.arange(len(events)), weights)
        events, times, scores = events[indices], times[indices], scores[indices]
    try:
        c, correct, discordant, tied, _ = reference_concordance(
            events, times, scores, tolerance
        )
    except ValueError:
        return None
    return c, correct + discordant + tied, discordant


@pytest.mark.parametrize("seed", range(20))
@pytest.mark.parametrize("n", [0, 1, 2, 8, 30])
def test_grouped_counts_match_independent_pair_definition(seed, n):
    rng = np.random.default_rng(seed)
    events = rng.random(n) < 0.6
    times = rng.integers(0, 5, n).astype(float)
    scores = rng.integers(-3, 4, n).astype(float)
    for tolerance in (0.0, 1e-8, 0.5):
        for weights in (None, np.zeros(n, dtype=np.int64), rng.integers(0, 4, n)):
            assert concordance(events, times, scores, tolerance, weights) == expected(
                events, times, scores, tolerance, weights
            )


def test_subtraction_tie_boundaries_and_pool_reassignment():
    tolerance = 1e-8
    scores = np.array(
        [
            -tolerance,
            np.nextafter(-tolerance, -np.inf),
            0.0,
            np.nextafter(tolerance, 0),
            tolerance,
            np.nextafter(tolerance, np.inf),
            1.0,
            1.0 + tolerance,
        ]
    )
    events = np.array([1, 0, 1, 1, 0, 1, 0, 1], dtype=bool)
    times = np.array([1, 1, 2, 2, 3, 3, 4, 5], dtype=float)
    sorted_scores = np.sort(scores, kind="stable")
    pool = ConcordancePool(events, times, sorted_scores, tolerance)
    rng = np.random.default_rng(923)
    for _ in range(25):
        ranks = rng.permutation(len(scores))
        weights = rng.integers(0, 4, len(scores))
        value = pool.evaluate(ranks, weights)
        assert value == expected(
            events, times, sorted_scores[ranks], tolerance, weights
        )
        assert pool.evaluate(ranks, weights) == value


def test_large_integer_pair_counts_and_weighted_products():
    n = 100_000
    events = np.arange(n) < n // 2
    times = np.where(events, 1.0, 2.0)
    scores = events.astype(float)
    assert concordance(events, times, scores, 0) == (1.0, 2_500_000_000, 0)
    weights = np.array([10_000_000_000, 10_000_000_000], dtype=np.int64)
    assert concordance(
        np.array([True, False]), np.array([1.0, 2.0]), np.array([1.0, 0.0]), 0, weights
    ) == (1.0, 100_000_000_000_000_000_000, 0)


def test_simultaneous_onsets_do_not_compare_but_censorings_do():
    assert (
        concordance(
            np.array([True, True]), np.array([1.0, 1.0]), np.array([2.0, 1.0]), 0
        )
        is None
    )
    assert concordance(
        np.array([True, False]), np.array([1.0, 1.0]), np.array([2.0, 1.0]), 0
    ) == (1.0, 1, 0)
