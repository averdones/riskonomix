"""Allocation invariants, independent checking, and exact metric parity."""

import dataclasses

import numpy as np
import pytest
from concordance_oracle import reference_concordance
from helpers import SANITY
from sklearn.metrics import roc_curve

from riskonomix.allocation import allocate_scores
from riskonomix.concordance import concordance
from riskonomix.config import load_settings
from riskonomix.prediction import Endpoint, binary_auc, harrell_c_index


def config(**overrides):
    settings, _ = load_settings(
        SANITY,
        {
            "prediction.age_density_allocation.enabled": True,
            **{
                f"prediction.age_density_allocation.{k}": v
                for k, v in overrides.items()
            },
        },
    )
    return settings.prediction.age_density_allocation


def allocate(records, original, noise, *, generator="gaussian_cindex", cfg=None, **kw):
    return allocate_scores(
        tuple(records),
        original,
        np.full(len(records), 50.0),
        np.resize(["A", "B", "C", "D"], len(records)),
        noise,
        cfg or config(),
        generator=generator,
        target=kw.pop("target", 0.7),
        tie_tolerance=kw.pop("tie_tolerance", 1e-8),
        **kw,
    )


def sample(n=400, seed=202):
    rng = np.random.default_rng(seed)
    times = rng.integers(1, 21, n) * 0.5
    statuses = np.resize(
        [
            "incident",
            "event_free",
            "incident",
            "competing_death",
            "incomplete",
            "occult",
            "resolved",
        ],
        n,
    )
    records = tuple(
        Endpoint(str(i), str(status), float(time), (21 - time * 2) / 21)
        for i, (status, time) in enumerate(zip(statuses, times, strict=True))
    )
    return records, rng.normal(size=n), rng.normal(size=n)


@pytest.mark.parametrize("generator", ["gaussian_auc", "roc_curve"])
def test_binary_permutation_preserves_exact_roc_auc_and_excluded_scores(generator):
    records, original, noise = sample()
    before = original.copy()
    result = allocate(
        records,
        original,
        noise,
        generator=generator,
        cfg=config(beta_age=0.1, density_effect={"A": 0, "B": 0.2, "C": 0.4, "D": 0.6}),
    )
    cases = np.array([e.status == "incident" for e in records])
    controls = np.array(
        [e.status in {"event_free", "competing_death"} for e in records]
    )
    for mask in (cases, controls):
        np.testing.assert_array_equal(
            np.sort(original[mask]), np.sort(result.scores[mask])
        )
    np.testing.assert_array_equal(
        original[~(cases | controls)], result.scores[~(cases | controls)]
    )
    assert binary_auc(records, original) == binary_auc(records, result.scores)
    for old, new in zip(
        roc_curve(
            cases[cases | controls], original[cases | controls], drop_intermediate=False
        ),
        roc_curve(
            cases[cases | controls],
            result.scores[cases | controls],
            drop_intermediate=False,
        ),
        strict=True,
    ):
        np.testing.assert_array_equal(old, new)
    np.testing.assert_array_equal(original, before)
    assert not result.scores.flags.writeable


def test_deterministic_density_and_age_order_and_identity_ties():
    records = tuple(Endpoint(i, "incident", 1, 1) for i in ("z", "a", "m", "b"))
    result = allocate_scores(
        records,
        [40, 10, 30, 20],
        [50, 50, 60, 50],
        ["A", "D", "A", "A"],
        np.zeros(4),
        config(
            beta_age=0.1,
            noise_sd=0,
            density_effect={"A": 0, "B": 0.2, "C": 0.4, "D": 0.6},
        ),
        generator="gaussian_auc",
        target=0.7,
        tie_tolerance=1e-8,
    )
    np.testing.assert_array_equal(result.scores, [20, 30, 40, 10])
    assert result.reason == "undefined_binary_auc_missing_class"


def test_cindex_reaches_target_on_final_pool_with_fixed_noise():
    records, original, noise = sample(n=800)
    cfg = config(density_effect={"A": 0, "B": 0.2, "C": 0.4, "D": 0.6})
    result = allocate(records, original, noise, cfg=cfg)
    assert result.success
    assert abs(result.achieved - 0.7) <= cfg.tolerance
    assert result.achieved == harrell_c_index(records, result.scores)
    np.testing.assert_array_equal(np.sort(original), np.sort(result.scores))
    for coefficient, achieved in result.trace:
        frozen = allocate(
            records, original, noise, cfg=cfg, fixed_coefficient=coefficient
        )
        assert frozen.achieved == achieved
    repeat = allocate(records, original, noise, cfg=cfg)
    assert result.trace == repeat.trace
    np.testing.assert_array_equal(result.scores, repeat.scores)
    # Reverse density covariates too through the direct interface.
    reverse = allocate_scores(
        records[::-1],
        original[::-1],
        np.full(len(records), 50),
        np.resize(["A", "B", "C", "D"], len(records))[::-1],
        noise[::-1],
        cfg,
        generator="gaussian_cindex",
        target=0.7,
        tie_tolerance=1e-8,
    )
    assert result.trace == reverse.trace
    np.testing.assert_array_equal(result.scores, reverse.scores[::-1])


def test_validation_coefficient_is_not_refitted():
    records, original, noise = sample()
    result = allocate(records, original, noise)
    checked = allocate(
        records, original, noise[::-1], fixed_coefficient=result.coefficient
    )
    assert len(checked.trace) == 1
    assert checked.coefficient == result.coefficient


def test_nonmonotone_final_score_ties_do_not_reject_an_interior_target():
    # Only a/b compare. Both outrank early censorings as b increases, moving
    # through differently spaced parts of the fixed numerical score pool.
    records = (
        Endpoint("a", "incident", 2, 1),
        Endpoint("b", "incident", 3, 0.8),
        Endpoint("c", "competing_death", 1, 0),
        Endpoint("d", "competing_death", 1, 0),
    )
    result = allocate(
        records,
        [0, 1, 1.1, 10],
        [2, 0, 3, 6],
        target=0.5,
        tie_tolerance=0.2,
        cfg=config(coefficient_upper=8, tolerance=1e-12),
    )
    assert result.trace[:2] == ((0, 1), (8, 1))
    assert result.success
    assert result.achieved == harrell_c_index(records, result.scores, 0.2) == 0.5


@pytest.mark.parametrize(
    "override,match",
    [
        (
            {"density_effect": {"A": 0, "B": 0, "C": 0, "D": 0, "E": 1}},
            "Unknown configuration path",
        ),
        ({"noise_sd": -1}, "greater than or equal"),
        ({"beta_age": float("nan")}, "finite"),
        ({"coefficient_lower": 2, "coefficient_upper": 1}, "increasing"),
        ({"max_iterations": 0}, "greater than"),
    ],
)
def test_invalid_allocation_configuration_is_rejected(override, match):
    with pytest.raises(ValueError, match=match):
        config(**override)


def test_allocation_configuration_is_recursively_immutable_and_needs_density():
    cfg = config()
    with pytest.raises(ValueError, match="frozen"):
        cfg.density_effect.A = 2
    with pytest.raises(ValueError, match="requires density"):
        load_settings(
            SANITY,
            {
                "prediction.age_density_allocation.enabled": True,
                "density.mechanism": "none",
            },
        )


def test_discrete_unreachable_target_keeps_best_and_never_claims_success():
    records = (Endpoint("a", "incident", 1, 1), Endpoint("b", "event_free", 10, 0))
    result = allocate(records, [1, 0], [0, 1], cfg=config(max_iterations=12))
    assert not result.success
    assert result.reason == "search_exhausted_without_target_tolerance"
    assert len(result.trace) == 12
    assert (
        result.coefficient
        == min(result.trace, key=lambda p: (abs(p[1] - 0.7), p[0]))[0]
    )
    assert result.achieved == harrell_c_index(records, result.scores)


def test_constant_pool_and_no_comparisons():
    records, _, noise = sample(n=100)
    result = allocate(records, np.ones(100), noise, cfg=config(max_iterations=5))
    assert not result.success
    assert result.achieved == 0.5
    result = allocate([Endpoint("x", "occult", 0, 0)], [3], [2])
    assert result.achieved is None
    assert not result.success
    assert result.reason == "undefined_metric_no_comparable_pairs"


def test_disabled_ignores_covariates_noise_and_preserves_scores():
    records, original, _ = sample()
    result = allocate_scores(
        records,
        original,
        [],
        [],
        [],
        config(enabled=False),
        generator="gaussian_cindex",
        target=0.7,
        tie_tolerance=1e-8,
    )
    np.testing.assert_array_equal(original, result.scores)
    assert result.trace == ()
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.coefficient = 5  # ty: ignore[invalid-assignment]


def test_enabled_zero_effects_still_reassign_and_common_age_shift_does_not():
    records, original, noise = sample()
    result = allocate(records, original, noise, generator="gaussian_auc")
    assert not np.array_equal(original, result.scores)
    shifted = allocate(
        records,
        original,
        noise,
        generator="gaussian_auc",
        cfg=config(beta_age=0.1, reference_age=40),
    )
    np.testing.assert_array_equal(result.scores, shifted.scores)


@pytest.mark.parametrize("densities", [["A", "X"], ["A"], [None, "B"]])
def test_missing_invalid_density_is_rejected(densities):
    records = (Endpoint("a", "incident", 1, 1), Endpoint("b", "event_free", 10, 0))
    with pytest.raises(ValueError, match="density"):
        allocate_scores(
            records,
            [1, 2],
            [50, 50],
            densities,
            [0, 0],
            config(),
            generator="roc_curve",
            target=None,
            tie_tolerance=1e-8,
        )


@pytest.mark.parametrize("tolerance", [0, 1e-8, 0.02, 1.0])
@pytest.mark.parametrize("seed", range(8))
def test_tree_metric_matches_reference_with_floating_boundaries_and_weights(
    seed, tolerance
):
    rng = np.random.default_rng(seed)
    n = 80
    events = rng.random(n) < 0.4
    times = rng.integers(1, 10, n).astype(float)
    base = np.round(rng.normal(size=n), 1)
    base[:8] = [
        0,
        tolerance,
        -tolerance,
        np.nextafter(tolerance, np.inf),
        np.nextafter(tolerance, -np.inf),
        1,
        1 + tolerance,
        1 - tolerance,
    ]
    expected = reference_concordance(events, times, base, tied_tol=tolerance)
    actual = concordance(events, times, base, tolerance)
    assert actual == (expected[0], sum(expected[1:4]), expected[2])
    weights = rng.multinomial(n, np.full(n, 1 / n))
    indices = np.repeat(np.arange(n), weights)
    expected = reference_concordance(
        events[indices], times[indices], base[indices], tied_tol=tolerance
    )
    assert concordance(events, times, base, tolerance, weights) == (
        expected[0],
        sum(expected[1:4]),
        expected[2],
    )
