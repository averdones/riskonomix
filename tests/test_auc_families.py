"""Contracts for scalar AUC families, native score laws and portable diagnostics."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from scipy.integrate import quad
from scipy.special import ndtr

from riskonomix import Study, StudyResults
from riskonomix.auc import construct_law
from riskonomix.config import AUCDefinition, ModelCard, load_settings
from riskonomix.inspection import inspect_bundle
from riskonomix.persistence import fingerprints, model_fingerprint
from riskonomix.prediction import Endpoint, FamilyAUCGenerator, GaussianAUCGenerator
from riskonomix.sensitivity import expand_scenarios
from riskonomix.study import generator_for

EXPERIMENT = Path(__file__).parent / "fixtures/experiments/auc_families.toml"


IDS = ("equal", "unequal", "wider", "narrower", "power", "reverse", "logistic", "beta")


def definition(key, changes=None):
    settings, _ = load_settings(
        EXPERIMENT,
        {
            f"models.{key}.definition.{path}": value
            for path, value in (changes or {}).items()
        },
    )
    spec = settings.model_definition(key)
    assert isinstance(spec, AUCDefinition)
    return settings, spec


@pytest.mark.parametrize("key", IDS)
@pytest.mark.parametrize("target", [0.5, 0.75, 0.91])
def test_population_area_and_conditional_quantiles(key, target):
    settings, spec = definition(key, {"target": target})
    law = construct_law(spec, settings.prediction.auc_defaults, 1)
    assert law.theoretical_auc == pytest.approx(target, abs=1e-12)
    assert quad(lambda f: float(law.tpr(f)), 0, 1, epsabs=1e-10, epsrel=1e-10)[
        0
    ] == pytest.approx(target, abs=2e-9)
    z = np.array([-7, -4, -2, -0.3, 0, 0.5, 2, 4, 7])
    quantiles = law.case_z(z)
    assert np.all(np.diff(quantiles) > 0)
    np.testing.assert_allclose(law.tpr(ndtr(-quantiles)), ndtr(-z), atol=1e-9)
    np.testing.assert_array_equal(law.tpr([0, 1]), [0, 1])
    if key in {"wider", "narrower", "beta"}:
        assert np.max(np.diff(law.tpr(np.linspace(0, 1, 201)), n=2)) < 1e-11


@pytest.mark.parametrize(
    ("key", "expected_ratio", "expected_tpr"),
    [("wider", 2.176015745, 0.375515), ("narrower", 0.322710669, 0.123031)],
)
def test_proper_binormal_independent_latent_gaussian_reference(
    key, expected_ratio, expected_tpr
):
    settings, spec = definition(key, {"target": 0.75})
    law = construct_law(spec, settings.prediction.auc_defaults, 1)
    ratio = float(dict(law.parameters)["variance_ratio"])
    assert ratio == pytest.approx(expected_ratio, abs=2e-9)
    assert float(law.tpr(0.05)) == pytest.approx(expected_tpr, abs=1e-6)

    # Independent P(|Y_case| > |Y_control|) integral in the underlying normal variables.
    def integrand(z):
        radius = np.sqrt(ratio) * abs(z + np.sqrt(ratio))
        probability = ndtr(radius - 1) - ndtr(-radius - 1)
        return (
            np.exp(-z * z / 2)
            / np.sqrt(2 * np.pi)
            * (probability if key == "wider" else 1 - probability)
        )

    area = quad(integrand, -12, 12, points=[-np.sqrt(ratio)], epsabs=1e-12)[0]
    assert abs(area - 0.75) < 1e-11


@pytest.mark.parametrize("key", ["equal", "unequal", "power", "reverse", "logistic"])
def test_below_chance_targets_are_preserved(key):
    settings, spec = definition(key, {"target": 0.3})
    law = construct_law(spec, settings.prediction.auc_defaults, 1)
    assert quad(law.tpr, 0, 1)[0] == pytest.approx(0.3, abs=1e-8)


def test_beta_extreme_case_quantiles_keep_tail_ordering():
    settings, spec = definition("beta", {"target": 0.99})
    law = construct_law(spec, settings.prediction.auc_defaults, 1)
    q = law.case_z(np.array([4.0, 5.0, 7.0, 9.0]))
    assert np.isfinite(q).all() and np.all(np.diff(q) > 0)


@pytest.mark.parametrize("key", IDS)
@pytest.mark.parametrize("weight", [None, 0.0, 0.5, 1.0])
def test_only_occult_scores_change_with_interpolation(key, weight):
    policy = (
        {"kind": "gaussian_noise"}
        if weight is None
        else {"kind": "quantile_interpolation", "case_weight": weight}
    )
    settings, spec = definition(key, {"occult_scores": policy})
    generator = generator_for(settings, key)
    assert isinstance(generator, (FamilyAUCGenerator, GaussianAUCGenerator))
    statuses = [
        "incident",
        "event_free",
        "competing_death",
        "occult",
        "incomplete",
        "resolved",
    ]
    endpoints = tuple(
        Endpoint(str(i), status, 1.0, 0.5) for i, status in enumerate(statuses)
    )
    e = np.array([0.7, 0.7, 0.7, 0.7, 12.0, -3.0])
    state = generator.fit(endpoints, e)
    scores = generator.predict(endpoints, e, state)
    expected = e[3] if weight is None else (1 - weight) * scores[1] + weight * scores[0]
    assert scores[3] == pytest.approx(expected)
    if key == "equal" and weight == 0.5:
        assert scores[3] == e[3]
    np.testing.assert_array_equal(scores[[1, 4, 5]], scores[[2, 4, 5]])
    np.testing.assert_array_equal(scores[4:], e[4:])
    assert spec.source.metric == "binary_auc" and state.n_comparable == 2
    np.testing.assert_array_equal(
        generator.predict(endpoints[::-1], e[::-1], state), scores[::-1]
    )
    if key != "equal":
        assert state.coefficient is None and not state.trace
        missing = generator.fit(endpoints[1:], e[1:])
        assert missing.success and missing.achieved is None and missing.law == state.law
        independent = generator.validate(endpoints[1:], e[1:], missing)
        assert not independent.valid and independent.achieved is None


def test_defaults_switches_and_invalid_parameters():
    settings, spec = definition("equal")
    raw = spec.model_dump(
        exclude={"generator", "label", "construction", "roc_family", "occult_scores"}
    )
    card = ModelCard.model_validate(
        {
            "id": "sample",
            "label": "Sample",
            "noise_identity": "sample",
            "origin": "illustrative",
            "auc": {**raw, "roc_family": {"kind": "beta"}},
        }
    )
    assert card.auc and card.auc.construction == "analytic"
    assert card.auc.roc_family.model_dump() == {"kind": "beta", "concentration": 2.0}
    _, switched = definition(
        "beta", {"roc_family.kind": "proper_binormal", "roc_family.noncentrality": 0.0}
    )
    assert switched.roc_family.model_dump() == {
        "kind": "proper_binormal",
        "noncentrality": 0.0,
        "branch": "case_wider",
    }
    central = construct_law(switched, settings.prediction.auc_defaults, 1)
    assert float(dict(central.parameters)["variance_ratio"]) == pytest.approx(
        np.tan(np.pi * 0.7 / 2) ** 2
    )
    for key, changes in [
        ("equal", {"roc_family.kind": "beta", "construction": "fit"}),
        ("equal", {"generator": "gaussian_auc", "roc_family.kind": "beta"}),
        ("equal", {"roc_family.kind": ["beta"]}),
        ("beta", {"target": 0.45}),
        ("wider", {"target": 0.49}),
        ("beta", {"roc_family.concentration": 4}),
        ("beta", {"roc_family.sd_ratio": 2}),
        ("unequal", {"roc_family.sd_ratio": 0}),
        ("wider", {"roc_family.branch": "wrong"}),
        ("wider", {"roc_family.noncentrality": -1}),
        ("power", {"roc_family.theta": 0.5}),
        (
            "equal",
            {
                "occult_scores.kind": "quantile_interpolation",
                "occult_scores.case_weight": 1.1,
            },
        ),
    ]:
        with pytest.raises(ValueError):
            definition(key, changes)
    with pytest.raises(ValueError, match="Unknown configuration path"):
        load_settings(
            "config/verification/sanity_check.toml",
            {"models.model_a_cindex_070.definition.roc_family.kind": "beta"},
        )


def test_selected_family_cache_dependencies_and_sensitivity():
    base, _ = definition("beta")
    changed, _ = definition("beta", {"roc_family.concentration": 2.5})
    occult, _ = definition("beta", {"occult_scores.case_weight": 0.8})
    unrelated, _ = load_settings(EXPERIMENT, {"prediction.auc_defaults.sd_ratio": 1.7})
    for s in (changed, occult):
        assert model_fingerprint(s, "beta", "histories") != model_fingerprint(
            base, "beta", "histories"
        )
        assert model_fingerprint(s, "wider", "histories") == model_fingerprint(
            base, "wider", "histories"
        )
        for stage in ("histories", "clinical_calibration", "detection_calibration"):
            assert fingerprints(s)[stage] == fingerprints(base)[stage]
    assert model_fingerprint(unrelated, "beta", "histories") == model_fingerprint(
        base, "beta", "histories"
    )
    assert model_fingerprint(unrelated, "unequal", "histories") != model_fingerprint(
        base, "unequal", "histories"
    )
    scenarios, _ = load_settings(
        EXPERIMENT,
        {
            "sensitivity.areas": ["accuracy"],
            "sensitivity.models": ["beta"],
            "sensitivity.targets": [0.45, 0.8],
            "sensitivity.accuracy_tests": ["individual"],
        },
    )
    variants = expand_scenarios(scenarios)[1:]
    assert len(variants) == 2
    assert variants[0].settings is None and "beta" in str(variants[0].reason)
    assert variants[1].settings is not None
    valid = variants[1].settings.model_definition("beta")
    assert isinstance(valid, AUCDefinition)
    assert (
        valid.target == 0.8
        and valid.roc_family == base.model_definition("beta").roc_family
    )


def test_failed_population_inversion_retains_diagnostics():
    settings, _ = load_settings(
        EXPERIMENT, {"prediction.auc_defaults.solver_iterations": 1}
    )
    generator = generator_for(settings, "wider")
    assert isinstance(generator, FamilyAUCGenerator)
    endpoints = (
        Endpoint("case", "incident", 1.0, 0.5),
        Endpoint("control", "event_free", 1.0, 0.0),
    )
    failed = generator.fit(endpoints, np.array([0.2, -0.4]))
    assert not failed.success and failed.law is None and failed.achieved is None
    assert failed.iterations == 1 and "inversion failed" in str(failed.reason)


@pytest.mark.integration
def test_family_bundle_relocation_and_fixed_draws(tmp_path, monkeypatch):
    import riskonomix.study as workflow

    overrides = {
        "execution.output_root": str(tmp_path / "out"),
        "execution.cache_root": str(tmp_path / "cache"),
        "execution.workers": 1,
        "execution.progress": False,
        "population.calibration_n": 150,
        "population.validation_n": 130,
        "population.cohort_n": 16,
        "population.replications": 2,
        "clinical_calibration.reference_tumors": 400,
        "detection_calibration.reference_histories": 1000,
        "detection_calibration.validation_histories": 1000,
        "prediction.bootstrap_samples": 5,
        "presentation.render": False,
        "screening.cutoff_mode": "hard",
        "models.narrower.definition.score_scale": {"kind": "native"},
        "prediction.age_density_allocation.enabled": True,
    }
    prepared = Study.from_toml(EXPERIMENT, overrides=overrides).prepare()
    with pytest.raises(ValueError, match="[Ss]tale|prepare"):
        prepared.run(overrides={"models.beta.definition.roc_family.concentration": 2.3})
    run = prepared.run()
    points = run.table("auc_operating_points")
    assert set(points["model_id"]) == set(IDS)
    assert run.table("roc_vertices").is_empty()
    predictions = run.table("predictions")
    for status in ("event_free", "competing_death", "incomplete"):
        groups = (
            predictions.filter(pl.col("endpoint_status") == status)
            .group_by("woman_id")
            .agg(pl.col("native_original_score").n_unique().alias("values"))
        )
        assert (groups["values"] <= 1).all()
    curves = points.filter(pl.col("fpr") == 0.05)
    assert curves["tpr"].n_unique() == len(IDS)
    path = tmp_path / "moved"
    run.output_dir.rename(path)
    moved = StudyResults.load(path)
    monkeypatch.setattr(
        workflow, "noise_for", lambda *args: pytest.fail("Unexpected scientific draw")
    )
    monkeypatch.setattr(
        workflow.Study, "run", lambda *args: pytest.fail("Unexpected simulation")
    )
    inspection = inspect_bundle(path)
    assert inspection["checks"] == "passed"
    families = inspection["auc_families"]
    assert isinstance(families, dict) and families["beta"]["case_weight"] == 0.5
    assert moved.render_report()
    html = (path / "report.html").read_text()
    assert "ROC families assumed from AUC" in html and "proper_binormal" in html
    assert moved.table("predictions").equals(predictions)
    metadata = json.loads((path / "metadata/models.json").read_text())
    assert {m["state"]["law"]["kind"] for m in metadata} == {
        "binormal_equal",
        "binormal_unequal",
        "proper_binormal",
        "lehmann",
        "lehmann_reverse",
        "bilogistic",
        "beta",
    }
