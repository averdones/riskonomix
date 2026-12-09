"""Published density inputs, biological timing and exam attribution contracts."""

import math
from dataclasses import replace

import numpy as np
import pytest
from helpers import SANITY
from pydantic import ValidationError

import riskonomix.persistence as persistence
from riskonomix.clinical import (
    make_episode,
    onset_probability,
    population_onset_rate,
    prepare_candidate,
    simulate_branch,
)
from riskonomix.config import load_settings
from riskonomix.density import (
    DENSITIES,
    density_at,
    density_diagnostics,
    density_paths,
    derive_transitions,
    draw_density,
)
from riskonomix.detection import (
    DetectionModel,
    Performance,
    Reference,
    fit_detection,
    reference_histories,
)
from riskonomix.inputs import load_inputs
from riskonomix.treatment import CureModel


def settings(**overrides):
    return load_settings(SANITY, {"execution.progress": False, **overrides})[0]


def test_2018_marginals_transitions_and_population_mean_risk():
    data = load_inputs()
    np.testing.assert_allclose(
        data.density_prevalence[0], np.array([0.05, 0.35, 0.46, 0.13]) / 0.99
    )
    for i, matrix in enumerate(data.density_transitions):
        matrix = np.array(matrix)
        np.testing.assert_allclose(matrix.sum(axis=1), 1, atol=1e-12)
        np.testing.assert_allclose(
            np.array(data.density_prevalence[i]) @ matrix,
            data.density_prevalence[i + 1],
            atol=1e-12,
        )
        assert all(
            matrix[a, b] == 0 for a in range(4) for b in range(4) if a - b not in (0, 1)
        )
    means = np.sum(
        np.array(data.density_prevalence) * data.density_relative_risks, axis=1
    )
    np.testing.assert_allclose(means, [1.003939393939394, 1.0135, 1.0178])
    paths = density_paths(data)
    assert len(paths) == 12 and sum(w for _, w in paths) == pytest.approx(1)
    for i in range(3):
        np.testing.assert_allclose(
            [sum(w for p, w in paths if p[i] == d) for d in DENSITIES],
            data.density_prevalence[i],
        )
    with pytest.raises(ValueError, match="cannot be reached"):
        derive_transitions(((0.25,) * 4, (0.1, 0.2, 0.3, 0.4), (0.1, 0.2, 0.3, 0.4)))


def test_trajectory_sampling_preserves_process_keys_and_population_marginals():
    s, data = settings(), load_inputs()
    paths = [draw_density(s, data, ("verification", 0, n)) for n in range(10000)]
    for i in range(3):
        observed = np.array(
            [sum(p[i] == d for p in paths) / len(paths) for d in DENSITIES]
        )
        expected = np.array(data.density_prevalence[i])
        assert np.all(
            abs(observed - expected)
            < 5 * np.sqrt(expected * (1 - expected) / len(paths))
        )
    off = s.model_copy(
        update={"density": s.density.model_copy(update={"mechanism": "none"})}
    )
    for n in range(4):
        before = prepare_candidate(off, "verification", 0, n, data)
        after = prepare_candidate(s, "verification", 0, n, data)
        assert after.density == paths[n]
        assert after.other_death_age == before.other_death_age
        assert after.symptom_draws == before.symptom_draws
        assert after.screening_draws == before.screening_draws
        assert not before.density


def test_density_age_uses_exposure_time_before_forward_apc_lag():
    s, data = settings(), load_inputs()
    path = ("D", "C", "B")
    assert density_at(path, 39.5) is None
    assert density_at(path, 40) == density_at(path, 49.5) == "D"
    assert density_at(path, 50) == density_at(path, 64.5) == "C"
    assert density_at(path, 65) == density_at(path, 100) == "B"
    for age, risk in [
        (39.5, 1),
        (40, 1.46),
        (49.5, 1.46),
        (50, 1.25),
        (64.5, 1.25),
        (65, 0.94),
        (99.5, 0.94),
    ]:
        probability = onset_probability(age, 2020, s, data, density_at(path, age))
        base = population_onset_rate(age, 2020, s, data)
        assert -math.log1p(-probability) / 0.5 == pytest.approx(base * risk)
    with pytest.raises(ValueError, match="requires a density"):
        onset_probability(50, 2020, s, data)


def test_density_screen_curves_specificity_and_unavailable_ages():
    data = load_inputs()
    model = DetectionModel(
        "cisnet_2018_digital",
        tuple(
            (0.1 + i * 0.05, 0.5, 0.7, 0.9, 0.99, 1) for i in range(8) for _ in range(4)
        ),
        True,
    )
    assert model.probability(0.5, 64.5, 2020, data, density="D") == 0.25
    assert model.probability(0.5, 65, 2020, data, density="D") == pytest.approx(0.45)
    assert model.probability(0.2, 65, 2020, data, density="D") == 0
    assert data.screen_specificity(50, None, digital=True, density="D") == 0.857
    assert data.screen_specificity(65, 3, digital=True, density="C") == 0.887
    assert data.screen_specificity(50, 4.5, digital=True, density="A") == 0.903
    with pytest.raises(ValueError, match="requires age 50"):
        model.probability(1, 49, 2020, data, density="C")
    assert len(model.records()) == 32 * 7


def test_diagnosis_after_density_transition_belongs_to_original_exam():
    s = settings()
    s = s.model_copy(
        update={
            "detection_calibration": s.detection_calibration.model_copy(
                update={"screening_start_age": 62.5}
            )
        }
    )
    ages = np.arange(62.5, 65.5, 0.5)
    ref = Reference(
        ages,
        np.array([0.2, 0.2, 0.2, 0.2, 0.5, 1]).reshape(-1, 1),
        np.zeros((6, 1), bool),
        np.array([0, 0, 0, 0, 0, 1]).reshape(-1, 1),
        np.ones((6, 1), bool),
        np.ones(1),
        1,
        0,
        "fixture",
        np.array([3, 3, 3, 3, 3, 2]).reshape(-1, 1),
    )
    engine = Performance(ref, s, load_inputs())
    sensitivity, denominator, _ = engine.evaluate(
        np.array(((0.4, 0.4, 0.4, 0.4, 0.99, 1),) * 32)
    )
    original = engine.keys.index(("50-64", "D", "biennial", "invasive"))
    later = engine.keys.index(("65+", "C", "biennial", "invasive"))
    assert denominator[original] == pytest.approx(1)
    assert sensitivity[original] == pytest.approx(0.4)
    assert denominator[later] == 0


@pytest.mark.integration
def test_density_fit_and_independent_reference_are_fully_stratified():
    s = settings(
        **{
            "detection_calibration.reference_histories": 1000,
            "detection_calibration.validation_histories": 1000,
        }
    )
    model, fitted, validated, meta = fit_detection(s, load_inputs())
    assert model.density_specific and len(model.curves) == 32
    assert meta["calculation_defined"] and meta["optimizer_success"]
    assert len(fitted) == len(validated) == meta["target_count"] == 64
    assert {r["density"] for r in fitted} == set(DENSITIES)
    assert all(
        r["calculation_defined"] and r["effective_histories"] > 0
        for r in fitted + validated
    )
    assert any(not r["target_matched"] for r in validated)
    assert any(
        a["achieved"] != b["achieved"] for a, b in zip(fitted, validated, strict=True)
    )
    ref = reference_histories(s, load_inputs(), "validation", 40)
    assert ref.densities is not None and not ref.densities.flags.writeable


@pytest.mark.integration
def test_density_diagnostics_count_exposure_and_potential_episodes():
    s, data = settings(), load_inputs()
    histories = tuple(
        prepare_candidate(s, "evaluation", 0, n, data) for n in range(100)
    )
    rows = density_diagnostics(histories, s, data)
    assert len(rows) == 13
    assert sum(r["onsets"] for r in rows) == sum(len(h.episodes) for h in histories)
    assert all(r["onsets"] == r["lmp_onsets"] + r["progressive_onsets"] for r in rows)
    for band in ("40-49", "50-64", "65+"):
        assert sum(r["trajectory_count"] for r in rows if r["age_group"] == band) == 100
        assert sum(
            r["retained_prevalence"] for r in rows if r["age_group"] == band
        ) == pytest.approx(1)


def test_density_configuration_preserves_preparation_from_20():
    s = settings()
    assert s.population.preparation_age == 20
    assert s.screening.start_age == 50 and s.density.enabled
    with pytest.raises(ValidationError, match="ages 50 through 74"):
        settings(**{"population.entry_age": 40, "screening.start_age": 40})
    with pytest.raises(ValidationError, match="requires digital"):
        settings(**{"detection.mechanism": "registry_2013_film"})


def test_onset_and_screen_at50_record_different_density_exposure():
    s, data = settings(), load_inputs()
    history = replace(
        prepare_candidate(s, "evaluation", 0, 0, data),
        density=("D", "C", "B"),
        followup_age=50.5,
        other_death_age=None,
        preentry_diagnosis_age=None,
        eligible=True,
        episodes=(make_episode(s, ("boundary_fixture",), 0, 50, 50.5),),
    )
    detector = DetectionModel(
        "cisnet_2018_digital", ((0.4, 0.5, 0.7, 0.9, 0.99, 1),) * 32, True
    )
    result = simulate_branch(
        history, "conventional", None, None, s, data, CureModel(()), detector
    )
    events = result["clinical_events"]
    onset = next(e for e in events if e["event"] == "onset")
    screen = next(e for e in events if e["event"] == "screen")
    assert onset["time"] == screen["time"] == 0
    assert onset["density"] == "D" and onset["exposure_age"] == 49.5
    assert onset["relative_risk"] == 1.46
    assert screen["density"] == "C" and screen["specificity"] == 0.812
    assert screen["sensitivity"] == 0  # Onset has not grown within its first boundary.


@pytest.mark.parametrize(
    ("name", "changed"),
    [
        (
            "density_mammography.csv",
            {"detection_calibration", "branches", "valuation", "presentation"},
        ),
        (
            "density_relative_risk.csv",
            {
                "clinical_calibration",
                "detection_calibration",
                "histories",
                "models",
                "scores",
                "predictions",
                "branches",
                "valuation",
                "presentation",
            },
        ),
        (
            "density_transitions.csv",
            {
                "detection_calibration",
                "histories",
                "models",
                "scores",
                "predictions",
                "branches",
                "valuation",
                "presentation",
            },
        ),
        ("mammography_performance.csv", set()),
        ("reference/density_miglioretti_2016_appendix_2.csv", set()),
    ],
)
def test_density_cache_dependencies_do_not_mix_source_releases(
    monkeypatch, name, changed
):
    s = settings()
    before = persistence.fingerprints(s)
    hashes = persistence.input_hashes()
    monkeypatch.setattr(
        persistence, "input_hashes", lambda _: {**hashes, name: "changed-source"}
    )
    after = persistence.fingerprints(s)
    if "branches" in changed:
        changed = changed | {f"branch:{strategy}" for strategy in s.strategies}
    assert {stage for stage in before if before[stage] != after[stage]} == changed
