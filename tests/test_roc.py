"""Scientific contracts for complete ROC paths and independent frozen scores."""

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from helpers import ROC as CONFIG
from pydantic import ValidationError

from riskonomix.config import ROCDefinition, Settings, load_settings
from riskonomix.persistence import fingerprints
from riskonomix.prediction import Endpoint, binary_auc
from riskonomix.roc import ROCCurve, ROCCurveGenerator, diagnostics, load_roc


@pytest.fixture
def spec():
    settings, _ = load_settings(CONFIG)
    definition = settings.model_definition("model_c_roc_low_fpr")
    assert isinstance(definition, ROCDefinition)
    return definition


def generator():
    return ROCCurveGenerator(
        model_id="model_a", bootstrap_samples=16, confidence=0.95, tie_tolerance=1e-8
    )


def test_toy_curve_and_quantile_examples(spec):
    source = load_roc(spec, "incident_onset")
    assert source.curve.auc == pytest.approx(0.70)
    assert source.curve.boundaries == pytest.approx((1, 0.6, 0))
    assert source.curve.rates(0.6) == pytest.approx((0.2, 0.6))
    assert source.curve.quantile(0.70, case=True) == pytest.approx(0.80)
    assert source.curve.quantile(0.70, case=False) == pytest.approx(0.525)
    assert source.original_bytes == Path(spec.curve_path).read_bytes()
    assert "Sparse" in source.warnings[0]


@pytest.mark.parametrize(
    "vertices,auc",
    [
        (((0, 0), (1, 1)), 0.5),
        (((0, 0), (0, 1), (1, 1)), 1.0),
        (((0, 0), (1, 0), (1, 1)), 0.0),
        (((0, 0), (0.2, 0.6), (1, 1)), 0.7),
        (((0, 0), (0.3, 0.1), (0.3, 0.7), (0.8, 0.7), (1, 1)), 0.535),
    ],
)
def test_exact_reconstruction_vertices_interiors_and_zero_mass_gaps(vertices, auc):
    curve = ROCCurve(vertices)
    assert curve.auc == pytest.approx(auc)
    for j, (x, y) in enumerate(vertices):
        assert curve.rates(curve.boundaries[j]) == pytest.approx((x, y), abs=1e-14)
    for j, ((x0, y0), (x1, y1)) in enumerate(zip(vertices, vertices[1:], strict=False)):
        for fraction in (0.1, 0.5, 0.9):
            threshold = (
                curve.boundaries[j] * (1 - fraction)
                + curve.boundaries[j + 1] * fraction
            )
            assert curve.rates(threshold) == pytest.approx(
                (x0 + fraction * (x1 - x0), y0 + fraction * (y1 - y0)), abs=1e-14
            )
    for case in (False, True):
        percentiles = np.linspace(0, 1, 101)
        scores = curve.quantile(percentiles, case=case)
        assert np.isfinite(scores).all()
        assert (np.diff(scores) >= 0).all()
        np.testing.assert_allclose(
            curve.rates(scores)[int(case)], 1 - percentiles, atol=1e-14
        )
    thresholds = np.linspace(0, 1, 101)
    fpr, tpr = curve.rates(thresholds)
    np.testing.assert_allclose((fpr + tpr) / 2, 1 - thresholds, atol=1e-14)


def test_diagonal_and_endpoint_quantile_limits():
    u = np.array([0, 0.2, 0.7, 1])
    diagonal = ROCCurve(((0, 0), (1, 1)))
    np.testing.assert_array_equal(
        diagonal.quantile(u, case=False), diagonal.quantile(u, case=True)
    )
    perfect = ROCCurve(((0, 0), (0, 1), (1, 1)))
    np.testing.assert_array_equal(perfect.quantile([0, 1], case=True), [0.5, 1])
    np.testing.assert_array_equal(perfect.quantile([0, 1], case=False), [0, 0.5])
    for invalid in ([np.nan], [-1e-16], [1.1]):
        with pytest.raises(ValueError, match="percentiles"):
            diagonal.quantile(invalid, case=True)


def test_equal_auc_does_not_collapse_distinct_curves(spec):
    first = load_roc(spec, "incident_onset")
    second = load_roc(spec, "incident_onset", b"fpr,tpr\n0,0\n0.6,1\n1,1\n")
    assert first.curve.auc == pytest.approx(second.curve.auc)
    assert first.fingerprint != second.fingerprint
    assert first.curve.rates(0.6)[1] == pytest.approx(0.6)
    assert second.curve.rates(11 / 15) == pytest.approx((0.2, 1 / 3))
    assert first.curve.rates(0.3) == pytest.approx((0.6, 0.8))
    assert second.curve.rates(0.2) == pytest.approx((0.6, 1.0))
    assert first.curve.quantile(0.7, case=True) != second.curve.quantile(0.7, case=True)


@pytest.mark.parametrize(
    "content,match",
    [
        ("specificity,tpr\n0,0\n1,1\n", "header"),
        ("fpr,tpr,threshold\n0,0,1\n1,1,0\n", "header"),
        ("fpr,tpr\n0,0\n20,60\n1,1\n", "proportions"),
        ("fpr,tpr\n0,0\nnan,0.5\n1,1\n", "finite"),
        ("fpr,tpr\n0,0\ninf,0.5\n1,1\n", "finite"),
        ("fpr,tpr\n0,0\n-0.000000000000001,0.5\n1,1\n", "roundoff"),
        ("fpr,tpr\n0,0\n0.5,0.4\n0.4,0.6\n1,1\n", "ordered"),
        ("fpr,tpr\n0,0\n0.4,0.6\n0.5,0.4\n1,1\n", "ordered"),
        ("fpr,tpr\n0.2,0.6\n1,1\n", "endpoints"),
        ("fpr,tpr\n0,0\n0.2,0.6\n", "endpoints"),
        ("fpr,tpr\n0,0\n0,0\n", "complete path"),
        ("fpr,tpr\n0,0\nfoo,bar\n1,1\n", "numeric"),
        ("fpr,tpr\n0,0\n0.1\n1,1\n", "two coordinates"),
    ],
)
def test_invalid_coordinates_are_not_repaired(spec, content, match):
    with pytest.raises(ValueError, match=match):
        load_roc(spec, "incident_onset", content.encode())


def test_only_identical_consecutive_points_are_removed(spec):
    content = b"fpr,tpr\n0,0\n0,0\n0,0.5\n0.5,0.5\n1,1\n1,1\n"
    source = load_roc(spec, "incident_onset", content)
    assert source.removed_rows == (3, 7)
    assert source.curve.vertices == ((0, 0), (0, 0.5), (0.5, 0.5), (1, 1))
    assert source.original_bytes == content
    reverse = load_roc(spec, "incident_onset", b"fpr,tpr\n0,0\n1,0\n1,1\n")
    assert reverse.curve.auc == 0
    assert any("Below-chance" in warning for warning in reverse.warnings)


def test_source_transport_and_published_auc_are_explicit(spec):
    raw = spec.model_dump()
    raw["source"]["endpoint"] = "diagnosis"
    with pytest.raises(ValueError, match="transport mismatch"):
        load_roc(ROCDefinition.model_validate(raw), "incident_onset")
    raw.update(
        acknowledge_transport=True,
        transport_rationale="Illustrative diagnosis-to-onset transport",
    )
    source = load_roc(ROCDefinition.model_validate(raw), "incident_onset")
    assert any("Acknowledged transport" in warning for warning in source.warnings)
    raw["source"]["censoring_method"] = "unknown"
    assert any(
        "Unknown source censoring" in warning
        for warning in load_roc(
            ROCDefinition.model_validate(raw), "incident_onset"
        ).warnings
    )
    raw["source"]["published_auc"] = 0.80
    with pytest.raises(ValueError, match="Published AUC"):
        load_roc(ROCDefinition.model_validate(raw), "incident_onset")
    raw.update(
        acknowledge_auc_discrepancy=True,
        auc_discrepancy_rationale="Deliberately coarse digitization",
    )
    acknowledged = load_roc(ROCDefinition.model_validate(raw), "incident_onset")
    assert acknowledged.curve.auc == pytest.approx(0.70)
    assert any("Published AUC" in warning for warning in acknowledged.warnings)
    raw["transport_rationale"] = ""
    with pytest.raises(ValidationError, match="rationale"):
        ROCDefinition.model_validate(raw)


def test_large_sample_auc_operating_points_and_continuous_scores(spec):
    source = load_roc(spec, "incident_onset")
    model = generator()
    construction = model.construct(source)
    n = 20000
    endpoints = tuple(
        Endpoint(
            str(i),
            "incident" if i < n else "event_free",
            5 if i < n else 10,
            0.5 if i < n else 0,
        )
        for i in range(2 * n)
    )
    scores = model.predict(
        endpoints, np.random.default_rng(431).random(2 * n), construction
    )
    assert binary_auc(endpoints, scores) == pytest.approx(0.70, abs=0.012)
    assert np.mean(scores[:n] > 0.6) == pytest.approx(
        0.6, abs=5 * np.sqrt(0.6 * 0.4 / n)
    )
    assert np.mean(scores[n:] > 0.6) == pytest.approx(
        0.2, abs=5 * np.sqrt(0.2 * 0.8 / n)
    )
    assert len(np.unique(scores)) == 2 * n


def test_time_covariates_order_batch_and_unrelated_women_do_not_change_scores(spec):
    model = generator()
    construction = model.construct(load_roc(spec, "incident_onset"))
    endpoints = tuple(
        Endpoint(str(i), status, 3, 0.5)
        for i, status in enumerate(
            (
                "incident",
                "event_free",
                "competing_death",
                "incomplete",
                "occult",
                "resolved",
            )
        )
    )
    u = np.linspace(0.1, 0.9, len(endpoints))
    scores = model.predict(endpoints, u, construction)
    changed = tuple(replace(e, time=8, signal=0.1) for e in endpoints)
    np.testing.assert_array_equal(scores, model.predict(changed, u, construction))
    np.testing.assert_array_equal(
        scores, model.predict(endpoints[::-1], u[::-1], construction)[::-1]
    )
    np.testing.assert_array_equal(
        scores,
        np.concatenate(
            [
                model.predict(endpoints[:2], u[:2], construction),
                model.predict(endpoints[2:], u[2:], construction),
            ]
        ),
    )
    extended = (*endpoints, Endpoint("extra", "incident", 1, 0.9))
    np.testing.assert_array_equal(
        scores, model.predict(extended, np.append(u, 0.2), construction)[:-1]
    )
    np.testing.assert_array_equal(scores[3:], u[3:])


@pytest.mark.parametrize(
    "statuses",
    [
        ("event_free", "competing_death"),
        ("incident", "incomplete"),
        ("occult", "resolved"),
    ],
)
def test_undefined_validation_never_fails_construction(spec, statuses):
    model = generator()
    construction = model.construct(load_roc(spec, "incident_onset"))
    endpoints = tuple(
        Endpoint(str(i), status, 3, 0.5) for i, status in enumerate(statuses)
    )
    validation = model.validate(endpoints, [0.2, 0.8], construction)
    assert validation.achieved is None and not validation.valid
    assert validation.reason and validation.confidence_interval is None
    assert validation.target is validation.coefficient is None
    details = diagnostics(
        construction,
        endpoints,
        model.predict(endpoints, [0.2, 0.8], construction),
        1e-8,
    )
    assert not details["empirical"]
    assert all(
        row["reason"] == "undefined_missing_class"
        for row in details["operating_points"]
    )


def test_selected_roc_validation_and_immutability():
    settings, _ = load_settings(CONFIG)
    assert settings.analyses == ("valuation_psa", "sensitivity")
    with pytest.raises(ValidationError):
        settings.models.root = ()  # ty: ignore[invalid-assignment]
    with pytest.raises(ValidationError):
        settings.model_definition("model_c_roc_low_fpr").label = "changed"  # ty: ignore[invalid-assignment]
    raw = settings.model_dump(mode="json")
    assert Settings.model_validate(raw) == settings
    raw["models"]["model_c_roc_low_fpr"]["definition"]["target"] = 0.7
    with pytest.raises(ValidationError, match="target"):
        Settings.model_validate(raw)
    for override, match in [
        ({"prediction.horizon_years": 5}, "horizons"),
        (
            {"models.model_c_roc_low_fpr.definition.source.endpoint": "diagnosis"},
            "transport mismatch",
        ),
    ]:
        with pytest.raises(ValueError, match=match):
            load_settings(CONFIG, override)


def test_same_path_content_changes_only_prediction_and_downstream_fingerprints(
    tmp_path,
):
    curve = tmp_path / "curve.csv"
    curve.write_bytes(b"fpr,tpr\n0,0\n0.2,0.6\n1,1\n")
    settings, _ = load_settings(
        CONFIG,
        {"models.model_c_roc_low_fpr.definition.curve_path": str(curve)},
    )
    before = fingerprints(settings)
    curve.write_bytes(b"fpr,tpr\n0,0\n0.2,0.5\n1,1\n")
    after = fingerprints(settings)
    for key in ("histories", "clinical_calibration", "detection_calibration"):
        assert before[key] == after[key]
    for key in ("models", "predictions", "branches", "valuation", "presentation"):
        assert before[key] != after[key]


def test_roc_does_not_depend_on_gaussian_fitting_controls():
    original, _ = load_settings(CONFIG)
    changed, _ = load_settings(
        CONFIG,
        {
            "prediction.noise_sd": 2,
            "prediction.coefficient_upper": 256,
            "prediction.fit_tolerance": 0.001,
        },
    )
    assert fingerprints(original) == fingerprints(changed)


def test_occult_uniform_scores_preserve_equal_class_mixture_and_remain_excluded(spec):
    model = generator()
    construction = model.construct(load_roc(spec, "incident_onset"))
    u = np.asarray([0, 0.01, 0.2, 0.5, 0.99, 1.0])
    controls = tuple(Endpoint(str(i), "event_free", 10, 0) for i in range(len(u)))
    occult = tuple(replace(e, status="occult", time=0) for e in controls)
    scores = model.predict(occult, u, construction)
    np.testing.assert_array_equal(scores, u)
    assert not np.array_equal(scores, model.predict(controls, u, construction))
    fpr, tpr = construction.curve.rates(scores)
    np.testing.assert_allclose((fpr + tpr) / 2, 1 - u)
    check = model.validate(occult, u, construction)
    assert check.achieved is None and check.n_comparable == 0


def test_dense_roc_rate_interpolation_matches_interval_masses():
    vertices = [(0.0, 0.0)]
    for i in range(1, 101):
        vertices.extend(((i / 100, (i - 1) / 100), (i / 100, i / 100)))
    curve = ROCCurve(tuple(vertices))
    thresholds = np.concatenate((np.linspace(-0.1, 1.1, 401), curve.boundaries))
    expected = np.zeros((2, len(thresholds)))
    for low, high, control, case in curve.intervals():
        fraction = np.clip((high - thresholds) / (high - low), 0, 1)
        expected[0] += control * fraction
        expected[1] += case * fraction
    np.testing.assert_allclose(curve.rates(thresholds), expected, rtol=0, atol=2e-15)
    assert curve._rate_knots is curve._rate_knots


def test_packaged_roc_template_and_byte_order_marks_are_accepted():
    from importlib.resources import files

    from riskonomix.catalog import default_settings, model_templates

    content = files("riskonomix").joinpath("data/templates/roc_curve.csv").read_bytes()
    spec = ROCDefinition.model_validate(model_templates()["roc"]["definition"])
    endpoint = default_settings().prediction.endpoint
    assert load_roc(spec, endpoint, content).curve.auc > 0.5
    assert load_roc(spec, endpoint, b"\xef\xbb\xbf" + content).curve.auc > 0.5
