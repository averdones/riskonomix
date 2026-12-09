"""Information boundaries and empirical calibration contracts."""

import dataclasses

import numpy as np
import pytest
from concordance_oracle import reference_concordance
from sklearn.metrics import roc_auc_score

import riskonomix.prediction as prediction
from riskonomix.prediction import (
    Endpoint,
    GaussianAUCGenerator,
    GaussianCIndexGenerator,
    binary_auc,
    harrell_c_index,
)


def endpoint(name, status, time, signal=0):
    return Endpoint(name, status, time, signal)


def sample(seed=1, n=500):
    rng = np.random.default_rng(seed)
    records = []
    for i in range(n):
        if i % 4 == 0:
            cycle = int(rng.integers(1, 21))
            records.append(endpoint(str(i), "incident", cycle, (21 - cycle) / 21))
        elif i % 7 == 0:
            records.append(
                endpoint(str(i), "competing_death", int(rng.integers(1, 21)))
            )
        else:
            records.append(endpoint(str(i), "event_free", 20))
    return tuple(records), rng.normal(size=n)


def test_harrell_metric_includes_censoring_ties_and_incomplete_observations():
    records = [
        endpoint("a", "incident", 2, 0.8),
        endpoint("b", "incident", 2, 0.8),
        endpoint("c", "competing_death", 1),
        endpoint("d", "competing_death", 2),
        endpoint("e", "competing_death", 3),
        endpoint("f", "event_free", 4),
        endpoint("g", "incomplete", 4),
        endpoint("h", "occult", 0),
        endpoint("i", "resolved", 0),
    ]
    # Each incident compares with d/e/f/g: two losses, one win, one score tie.
    # Neither the earlier death nor the other event at the same time compares.
    scores = np.array([1, 1, 99, 99, 0, 1, 99, 99, 99])
    metric = GaussianCIndexGenerator(model_id="a", target=0.7)._metric(tuple(records))
    assert metric.n_comparable == 8
    assert harrell_c_index(records, scores) == 0.375


def test_incident_incident_ordering_is_counted_once():
    records = [endpoint("a", "incident", 1, 0.9), endpoint("b", "incident", 2, 0.8)]
    assert harrell_c_index(records, [2, 1]) == 1
    assert harrell_c_index(records, [1, 2]) == 0
    assert harrell_c_index(records, [1, 1]) == 0.5
    assert harrell_c_index(records, [1.1, 1], tie_tolerance=0.2) == 0.5


def test_undefined_metrics_are_rejected():
    records = [endpoint("a", "incident", 2, 0.9), endpoint("b", "incident", 2, 0.9)]
    with pytest.raises(ValueError, match="no comparable"):
        harrell_c_index(records, [1, 0])
    with pytest.raises(ValueError, match="both cases and controls"):
        binary_auc([records[0]], [1])


def test_auc_is_exact_and_incomplete_histories_are_not_controls():
    records = [
        endpoint("a", "incident", 1),
        endpoint("b", "incident", 2),
        endpoint("c", "event_free", 20),
        endpoint("d", "competing_death", 1),
        endpoint("e", "incomplete", 2),
    ]
    # Case scores 2 and 1; controls 1 and 0: credits 1 + 1 + 0.5 + 1.
    assert binary_auc(records, [2, 1, 1, 0, 100]) == 0.875
    assert binary_auc(records, [2, 1, 1, 0, -100]) == 0.875


@pytest.mark.parametrize("generator_cls", [GaussianCIndexGenerator])
def test_bracketed_calibration_reaches_target_and_is_deterministic(generator_cls):
    records, noise = sample()
    generator = generator_cls(model_id="model_a", target=0.7)
    first, second = generator.fit(records, noise), generator.fit(records, noise)
    assert first == second
    assert first.success
    assert abs(first.achieved - first.target) <= generator.tolerance
    assert first.trace[:2] == ((0, first.trace[0][1]), (128, first.trace[1][1]))
    assert first.coefficient == min(first.trace, key=lambda x: abs(x[1] - 0.7))[0]
    with pytest.raises(dataclasses.FrozenInstanceError):
        first.coefficient = 10


def test_fixed_noise_concordance_is_monotonic_in_signal_coefficient():
    records, noise = sample(17)
    signal = np.asarray([r.signal for r in records])
    values = [
        harrell_c_index(records, coefficient * signal + noise)
        for coefficient in np.linspace(0, 128, 101)
    ]
    assert np.all(np.diff(values) >= 0)


def test_empirical_steps_cannot_be_misreported_as_a_successful_fit():
    records = [endpoint("a", "incident", 1, 0.9), endpoint("b", "event_free", 20)]
    generator = GaussianCIndexGenerator(
        model_id="model_a", target=0.7, width_tolerance=1e-7
    )
    fitted = generator.fit(records, [-1, 0])
    assert not fitted.success
    assert fitted.reason == "coefficient_width_exhausted_without_target_tolerance"
    assert fitted.achieved is not None
    assert abs(fitted.achieved - fitted.target) > generator.tolerance
    with pytest.raises(ValueError, match="unsuccessful"):
        generator.predict(records, [0, 0], fitted)


def test_bracket_feasibility_and_iteration_exhaustion():
    records, noise = sample()
    above = GaussianCIndexGenerator(model_id="a", target=0.99, upper=0.001).fit(
        records, noise
    )
    below = GaussianCIndexGenerator(model_id="a", target=0.01).fit(records, noise)
    exhausted = GaussianCIndexGenerator(
        model_id="a", target=0.7, max_iterations=1, tolerance=1e-12
    ).fit(records, noise)
    assert above.reason == "target_above_bracket"
    assert below.reason == "target_below_bracket"
    assert exhausted.reason == "max_iterations_without_target_tolerance"
    assert exhausted.iterations == 1


def test_no_event_fit_returns_diagnostic_failure():
    fitted = GaussianCIndexGenerator(model_id="a", target=0.7).fit(
        [endpoint("a", "event_free", 20)], [0]
    )
    assert fitted.achieved is None
    assert not fitted.success
    assert fitted.n_comparable == 0
    assert fitted.reason == "undefined_metric_no_comparable_pairs"


@pytest.mark.parametrize(
    "generator_cls", [GaussianCIndexGenerator, GaussianAUCGenerator]
)
def test_validation_keeps_fit_frozen_and_has_independent_patient_uncertainty(
    generator_cls,
):
    records, noise = sample()
    generator = generator_cls(model_id="a", target=0.7, bootstrap_samples=40)
    fitted = generator.fit(records, noise)
    independent_records, independent_noise = sample(22)
    validation = generator.validate(independent_records, independent_noise, fitted)
    repeat = generator.validate(independent_records, independent_noise, fitted)
    assert validation == repeat
    assert validation.valid
    assert validation.coefficient == fitted.coefficient
    assert validation.confidence_interval is not None
    low, high = validation.confidence_interval
    assert 0 <= low < high <= 1
    assert validation.bootstrap_successes == 40
    assert validation.achieved != fitted.achieved
    assert generator.fit(records, noise) == fitted


@pytest.mark.parametrize(
    "generator_cls", [GaussianCIndexGenerator, GaussianAUCGenerator]
)
def test_status_specific_noise_predictions_are_preserved(generator_cls):
    records, noise = sample()
    generator = generator_cls(model_id="a", target=0.7)
    fitted = generator.fit(records, noise)
    excluded = [
        endpoint(str(i), status, 0, 100)
        for i, status in enumerate(["occult", "incomplete", "resolved"])
    ]
    np.testing.assert_array_equal(
        generator.predict(excluded, [2, -1, 0.5], fitted), [2, -1, 0.5]
    )


def test_auc_conditional_means_and_cindex_non_event_zero_signal():
    records, noise = sample()
    cindex = GaussianCIndexGenerator(model_id="a", target=0.7)
    auc = GaussianAUCGenerator(model_id="a", target=0.7)
    cfit, afit = cindex.fit(records, noise), auc.fit(records, noise)
    future = [endpoint("a", "incident", 1, 0.9), endpoint("b", "event_free", 20, 99)]
    np.testing.assert_array_equal(
        auc.predict(future, [0, 0], afit), [afit.coefficient / 2, -afit.coefficient / 2]
    )
    np.testing.assert_array_equal(
        cindex.predict(future, [0, 0], cfit), [cfit.coefficient * 0.9, 0]
    )


@pytest.mark.parametrize(
    "generator_cls", [GaussianCIndexGenerator, GaussianAUCGenerator]
)
def test_occult_noise_is_excluded_and_auc_is_centered_between_cases_and_controls(
    generator_cls,
):
    records, noise = sample()
    model = generator_cls(model_id="a", target=0.7)
    fit = model.fit(records, noise)
    records = [
        endpoint("case", "incident", 2, 0.8),
        endpoint("control", "event_free", 10),
        endpoint("occult", "occult", 0),
    ]
    # An occult score stays at the supplied noise draw for any fitted strength.
    for draw in (-4.2, 0.0, 8.6):
        scores = model.predict(records, [draw, draw, draw], fit)
        assert scores[2] == draw
        if generator_cls is GaussianAUCGenerator:
            assert scores[1] < scores[2] < scores[0]
            assert scores[2] == pytest.approx((scores[0] + scores[1]) / 2)
        else:
            assert scores[2] == scores[1]
        assert model._metric(tuple(records)).evaluate(scores) == model._metric(
            tuple(records[:2])
        ).evaluate(scores[:2])
    assert model._metric(tuple(records[1:])).n_comparable == 0


def test_wrong_model_fit_and_invalid_signals_are_rejected():
    records, noise = sample()
    fitted = GaussianCIndexGenerator(model_id="a", target=0.7).fit(records, noise)
    with pytest.raises(ValueError, match="identity"):
        GaussianCIndexGenerator(model_id="b", target=0.7).predict(
            records, noise, fitted
        )
    invalid = [endpoint("a", "incident", 1, 0.1), endpoint("b", "incident", 2, 0.9)]
    with pytest.raises(ValueError, match="nonincreasing"):
        GaussianCIndexGenerator(model_id="a", target=0.7).fit(invalid, [0, 0])


@pytest.mark.parametrize(
    "censored_status", ["event_free", "competing_death", "incomplete"]
)
def test_event_at_censoring_boundary_is_comparable(censored_status):
    records = [endpoint("a", "incident", 5, 0.6), endpoint("b", censored_status, 5)]
    assert harrell_c_index(records, [0.8, 0.3]) == 1.0
    assert harrell_c_index(records, [0.3, 0.8]) == 0.0


def test_incomplete_history_contributes_only_observed_ordering():
    records = [
        endpoint("alice", "incident", 2, 0.8),
        endpoint("beth", "incomplete", 4),
        endpoint("cara", "event_free", 10),
    ]
    assert harrell_c_index(records, [0.8, 0.9, 0.1]) == 0.5
    assert binary_auc(records, [0.8, 0.9, 0.1]) == 1.0
    records[1] = endpoint("beth", "incomplete", 1)
    assert harrell_c_index(records, [0.8, 0.9, 0.1]) == 1.0


@pytest.mark.parametrize("difference, expected", [(0, 0.5), (5e-9, 0.5), (2e-8, 1.0)])
def test_default_near_ties_match_scikit_survival(difference, expected):
    records = [endpoint("a", "incident", 1, 0.9), endpoint("b", "event_free", 10)]
    scores = [difference, 0.0]
    assert harrell_c_index(records, scores) == expected
    assert (
        harrell_c_index(records, scores)
        == reference_concordance(
            np.array([True, False]), np.array([1.0, 10.0]), scores
        )[0]
    )
    assert binary_auc(records, scores) == (0.5 if difference == 0 else 1.0)


@pytest.mark.parametrize(
    "statuses",
    [[], ["incomplete"], ["event_free", "competing_death"], ["occult", "resolved"]],
)
def test_no_events_produce_undefined_metrics(statuses):
    records = [endpoint(str(i), status, i + 1) for i, status in enumerate(statuses)]
    with pytest.raises(ValueError, match="undefined"):
        harrell_c_index(records, np.zeros(len(records)))
    with pytest.raises(ValueError, match="undefined"):
        binary_auc(records, np.zeros(len(records)))


@pytest.mark.parametrize("seed", range(5))
@pytest.mark.parametrize("tolerance", [0.0, 1e-8, 0.02])
def test_randomized_metrics_and_bootstraps_match_library_calls(seed, tolerance):
    rng = np.random.default_rng(seed)
    statuses = [
        "incident",
        "event_free",
        "competing_death",
        "incomplete",
        "occult",
        "resolved",
    ]
    records = tuple(
        endpoint(str(i), statuses[i % len(statuses)], float(rng.integers(1, 11)))
        for i in range(60)
    )
    scores = np.round(rng.normal(size=len(records)), 2)
    weights = rng.multinomial(len(records), np.full(len(records), 1 / len(records)))
    ci = np.array(
        [i for i, e in enumerate(records) if e.status not in {"occult", "resolved"}]
    )
    ai = np.array(
        [
            i
            for i, e in enumerate(records)
            if e.status in {"incident", "event_free", "competing_death"}
        ]
    )
    events = np.array([e.status == "incident" for e in records])
    times = np.array([e.time for e in records])
    cm = GaussianCIndexGenerator(
        model_id="a", target=0.7, tie_tolerance=tolerance
    )._metric(records)
    am = GaussianAUCGenerator(model_id="b", target=0.75)._metric(records)
    expected = reference_concordance(
        events[ci], times[ci], scores[ci], tied_tol=tolerance
    )
    assert cm.evaluate(scores) == expected[0]
    assert cm.n_comparable == sum(expected[1:4])
    assert am.evaluate(scores) == roc_auc_score(events[ai], scores[ai])
    assert am.n_comparable == int(events[ai].sum()) * int((~events[ai]).sum())
    repeated_c = np.repeat(ci, weights[ci])
    repeated_a = np.repeat(ai, weights[ai])
    assert (
        cm.bootstrap(scores, weights)
        == reference_concordance(
            events[repeated_c],
            times[repeated_c],
            scores[repeated_c],
            tied_tol=tolerance,
        )[0]
    )
    assert am.bootstrap(scores, weights) == pytest.approx(
        roc_auc_score(events[repeated_a], scores[repeated_a]), abs=1e-15
    )


@pytest.mark.parametrize(
    "generator_cls", [GaussianCIndexGenerator, GaussianAUCGenerator]
)
def test_bootstrap_without_comparisons_is_unavailable(generator_cls):
    records = (endpoint("a", "incident", 1, 0.9), endpoint("b", "event_free", 10))
    metric = generator_cls(model_id="a", target=0.7)._metric(records)
    assert metric.bootstrap(np.array([1.0, 0.0]), np.array([0, 2])) is None
    assert metric.bootstrap(np.array([1.0, 0.0]), np.array([2, 0])) is None


def test_calibration_identity_records_metric_settings_and_library_versions(monkeypatch):
    records, noise = sample(n=100)
    generator = GaussianCIndexGenerator(model_id="a", target=0.7)
    first = generator.fit(records, noise)
    changed = GaussianCIndexGenerator(model_id="a", target=0.7, tie_tolerance=0.01).fit(
        records, noise
    )
    assert changed.calibration_fingerprint != first.calibration_fingerprint
    real_version = prediction.version
    monkeypatch.setattr(
        prediction,
        "version",
        lambda name: "different" if name == "numpy" else real_version(name),
    )
    upgraded = generator.fit(records, noise)
    assert upgraded.calibration_fingerprint != first.calibration_fingerprint
    assert upgraded.trace == first.trace


def test_auc_has_no_custom_tie_option():
    records = [endpoint("a", "incident", 1), endpoint("b", "event_free", 10)]
    with pytest.raises(TypeError, match="tie_tolerance"):
        binary_auc(records, [1, 0], tie_tolerance=0.1)  # ty: ignore[unknown-argument]
    with pytest.raises(TypeError, match="tie_tolerance"):
        GaussianAUCGenerator(model_id="a", target=0.7, tie_tolerance=0.1)  # ty: ignore[unknown-argument]


def test_supplied_auc_has_no_sample_fitting_option():
    from scipy.special import ndtri

    with pytest.raises(ValueError, match="sample-based fitting"):
        GaussianAUCGenerator(model_id="a", target=0.75, construction="fit")
    generator = GaussianAUCGenerator(model_id="a", target=0.75)
    state = generator.construct()
    assert state.success and state.iterations == 0 and state.trace == ()
    assert state.achieved is None and dict(state.sample_counts)["total"] == 0
    assert state.coefficient == pytest.approx(np.sqrt(2) * ndtri(0.75))
