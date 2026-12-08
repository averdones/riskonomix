"""Source-defined examination metrics and independent digital preparation."""

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from riskonomix.config import load_settings
from riskonomix.detection import (
    DetectionModel,
    Performance,
    Reference,
    curve_constraints,
    fit_detection,
    reference_histories,
    window_diagnoses,
)
from riskonomix.inputs import load_inputs

CONFIG = Path(__file__).resolve().parents[1] / "config/verification/sanity_check.toml"


def settings(**overrides):
    return load_settings(
        CONFIG,
        {
            "execution.progress": False,
            "density.mechanism": "none",
            "detection_calibration.screening_start_age": 25.0,
            "detection_calibration.screening_stop_age": 84.0,
            **overrides,
        },
    )[0]


def test_digital_size_knots_age_boundaries_and_calendar_independence():
    model = DetectionModel(
        "cisnet_2018_digital",
        (
            (0.2, 0.4, 0.6, 0.8, 0.99, 1),
            (0.3, 0.5, 0.7, 0.9, 0.99, 1),
            (0.4, 0.6, 0.8, 0.95, 0.99, 1),
        ),
    )
    data = load_inputs()
    assert model.probability(0.2, 49, 2020, data) == 0
    assert model.probability(0.20001, 49, 2020, data) == 0.2
    assert model.probability(0.5, 50, 1900, data) == 0.3
    assert model.probability(0.5, 65, 2100, data) == 0.4
    assert model.probability(1.125, 50, 2020, data) == pytest.approx(0.6)
    assert model.probability(5, 70, 2020, data) == 0.99
    assert model.probability(8, 70, 2020, data) == 1
    with pytest.raises(ValueError, match="Invalid prepared"):
        DetectionModel("dbt", ())


def test_digital_specificity_uses_attended_screen_history():
    data = load_inputs()
    assert data.screen_specificity(40, None, digital=True) == 0.83
    assert data.screen_specificity(50, 1, digital=True) == 0.91
    assert data.screen_specificity(65, 2, digital=True) == 0.92
    assert data.screen_specificity(65, 3, digital=True) == 0.91
    assert data.screen_specificity(49, 4.5, digital=True) == 0.83
    assert data.screen_specificity(49, 4, digital=True) == 0.87
    assert data.screen_specificity(49, None) == 0.85


def reference(ages, sizes, diagnosis, in_situ=None, alive=None):
    sizes = np.array(sizes, dtype=float).reshape(-1, 1)
    return Reference(
        np.array(ages),
        sizes,
        np.zeros_like(sizes, dtype=bool)
        if in_situ is None
        else np.array(in_situ).reshape(-1, 1),
        np.array(diagnosis).reshape(-1, 1),
        np.ones_like(sizes, dtype=bool)
        if alive is None
        else np.array(alive).reshape(-1, 1),
        np.ones(1),
        1,
        0,
        "fixture",
    )


def test_twelve_month_window_uses_diagnosis_stage_and_stops_at_death():
    ref = reference(
        [25, 25.5, 26, 26.5],
        [0.5, 1, 2, 3],
        [0, 0.25, 0.5, 1],
        [True, False, False, False],
    )
    window = window_diagnoses(ref)
    # First half-year diagnosis .25 plus .75*.5 at 12 months; later death excluded.
    assert window[0, 0, 0] == pytest.approx(0.625)
    assert window[0, 0, 1] == 0
    stopped = replace(ref, alive=np.array([[True], [True], [False], [False]]))
    assert window_diagnoses(stopped)[0, 0, 0] == 0.25


def test_next_attended_screen_owns_same_boundary_cancer():
    ref = reference([25, 25.5, 26, 26.5], [0.2, 0.5, 1, 2], [0, 0.2, 1, 0])
    engine = Performance(ref, settings(), load_inputs())
    curves = np.array(((0.4, 0.4, 0.4, 0.4, 0.99, 1),) * 3)
    achieved, counts, _ = engine.evaluate(curves)
    # .2 are diagnosed before the next exam. Among .8 reaching the annual exam,
    # .32 screen-detected and .48 clinically diagnosed at that boundary belong
    # to the annual exam. They are never counted against the earlier exam too.
    assert counts[2] == pytest.approx(0.8)
    assert achieved[2] == pytest.approx(0.4)


@pytest.fixture(scope="module")
def digital_fit():
    s = settings(
        **{
            "detection_calibration.reference_histories": 400,
            "detection_calibration.validation_histories": 400,
        }
    )
    return s, fit_detection(s, load_inputs())


@pytest.mark.integration
def test_fit_has_independent_validation_and_preserves_mismatches(digital_fit):
    s, (model, calibration, validation, metadata) = digital_fit
    assert metadata["optimizer_success"] and metadata["calculation_defined"]
    assert metadata["retained_study_women"] == 0
    assert metadata["calibration_lmp_episodes"] > 0
    assert metadata["calibration_episodes"] > 400  # Renewed onset after LMP regression.
    assert len(calibration) == len(validation) == 32
    assert all(r["reference_role"] == "calibration" for r in calibration)
    assert all(r["reference_role"] == "validation" for r in validation)
    assert any(
        a["achieved"] != b["achieved"]
        for a, b in zip(calibration, validation, strict=True)
    )
    assert any(not r["target_matched"] for r in calibration)
    assert all(r["calculation_defined"] for r in calibration + validation)
    _, constraints = curve_constraints(load_inputs())
    free = np.array(model.curves)[:, :4].ravel()
    assert np.all(constraints.A @ free >= constraints.lb - 1e-8)
    for r in calibration + validation:
        assert r["difference_pp"] == pytest.approx((r["achieved"] - r["target"]) * 100)
        assert r["target_matched"] == (
            abs(r["difference_pp"]) <= s.detection_calibration.match_tolerance * 100
        )


@pytest.mark.integration
def test_reference_random_identity_and_immutable_arrays():
    s = settings()
    a = reference_histories(s, load_inputs(), "calibration", 200)
    b = reference_histories(s, load_inputs(), "calibration", 200)
    c = reference_histories(s, load_inputs(), "validation", 200)
    np.testing.assert_array_equal(a.sizes, b.sizes)
    assert not np.array_equal(a.sizes, c.sizes)
    with pytest.raises(ValueError):
        a.weights[0] = 0


@pytest.mark.integration
def test_unsupported_reference_preserves_failure_records():
    s = settings(
        **{
            "detection_calibration.reference_histories": 1,
            "detection_calibration.validation_histories": 1,
        }
    )
    _, calibration, validation, metadata = fit_detection(s, load_inputs())
    assert not metadata["calculation_defined"]
    assert any(r["reason"] == "no_reference_cancers" for r in calibration + validation)
