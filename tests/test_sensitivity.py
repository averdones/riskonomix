"""Exploratory scenario contracts, independent of simulation and rendering."""

from pathlib import Path

import numpy as np
import pytest
from helpers import ROC, SANITY, A, B, C, D
from pydantic import ValidationError

from riskonomix.config import ROCDefinition, Settings, load_settings
from riskonomix.persistence import fingerprints
from riskonomix.roc import ROCCurve, derive_roc, load_roc
from riskonomix.sensitivity import COMBINATIONS, expand_scenarios


def scenario_settings(**overrides):
    return load_settings(SANITY, overrides)[0]


def test_default_catalog_exact_expansion_and_baseline_reuse():
    settings = scenario_settings()
    scenarios = expand_scenarios(settings)
    runs = {s.run_id for s in scenarios if s.run_id != "baseline"}
    assert len(runs) == 25 + 2 * len(settings.sensitivity_models())
    assert all(s.settings is not None for s in scenarios)
    assert {
        area: len({s.run_id for s in scenarios if s.area == area} - {"baseline"})
        for area in ("disease", "treatment", "quality_of_life", "accuracy")
    } == {
        "disease": 8,
        "treatment": 10,
        "quality_of_life": 7,
        "accuracy": 2,
    }
    assert sum(s.run_id == "baseline" for s in scenarios) == 14
    for s in scenarios:
        assert s.settings is not None
        assert s.settings.strategies == settings.strategies
        assert s.settings.models[A] == settings.models[A]
        assert s.settings.population == settings.population
        assert (
            s.settings.economics.stage_decrement_durations
            == settings.economics.stage_decrement_durations
        )
        assert (
            s.settings.economics.screening_harm_years
            == settings.economics.screening_harm_years
        )
        if s.area == "disease":
            assert s.settings.models == settings.models


def test_selections_relative_to_experiment_and_grouped_treatment():
    settings = scenario_settings(
        **{
            "treatment.chemotherapy_effect": 0.5,
            "sensitivity.areas": ["treatment"],
            "sensitivity.treatment_tests": ["all"],
            "sensitivity.treatment_factors": [0.8, 1, 1.2],
        }
    )
    scenarios = expand_scenarios(settings)
    assert len(scenarios) == 4
    for s in scenarios[1:]:
        assert len(s.changes) == 4
        factors = set()
        for c in s.changes:
            assert isinstance(c.scenario, float) and isinstance(c.baseline, float)
            factors.add(round(c.scenario / c.baseline, 10))
        assert len(factors) == 1
        assert s.changes[0].baseline == 0.5
    assert len(expand_scenarios(scenario_settings(**{"sensitivity.areas": []}))) == 1
    with pytest.raises(ValidationError):
        scenario_settings(**{"sensitivity.disease_tests": ["unknown"]})


def test_individual_models_groups_duplicates_and_arbitrary_ids():
    raw = scenario_settings().model_dump(mode="json")
    raw["study_name"] = "arbitrary_research"
    raw["models"]["third_model"] = {
        **raw["models"][B],
        "noise_identity": "third stream",
    }
    raw["strategies"] = [A, B, "third_model", "conventional"]
    raw["sensitivity"]["areas"] = ["accuracy"]
    raw["sensitivity"]["accuracy_tests"] = ["individual", "all_selected"]
    settings = Settings.model_validate(raw)
    scenarios = expand_scenarios(settings)
    assert len({s.run_id for s in scenarios} - {"baseline"}) == 6
    for s in scenarios[1:]:
        assert s.settings is not None
        assert s.settings.models[A] == settings.models[A]
        for model in settings.models:
            if model not in s.affected_models:
                assert s.settings.models[model] == settings.models[model]
    raw["sensitivity"]["models"] = [B]
    raw["sensitivity"]["accuracy_changes"] = [-0.05, -0.05, 0, 0.05]
    scenarios = expand_scenarios(Settings.model_validate(raw))
    assert len(scenarios) == 7  # Six distinct explanatory labels plus baseline.
    assert len({s.run_id for s in scenarios} - {"baseline"}) == 2
    raw["sensitivity"]["models"] = [A]
    with pytest.raises(ValueError, match="nonreference"):
        Settings.model_validate(raw)


def test_combined_scenarios_have_exact_changes_and_no_recursion_expansion():
    settings = scenario_settings(
        **{
            "sensitivity.areas": [],
            "sensitivity.combined_scenarios": list(COMBINATIONS),
        }
    )
    scenarios = expand_scenarios(settings)
    assert len(scenarios) == 5
    for s in scenarios[1:]:
        assert s.settings is not None
        growth, harms, accuracy = COMBINATIONS[s.test]
        assert (
            s.settings.disease.growth_mean_per_month
            == settings.disease.growth_mean_per_month * (0.8, 1.2)[growth]
        )
        assert (
            s.settings.treatment.hormonal_effect
            == settings.treatment.hormonal_effect * (0.8, 1.2)[growth]
        )
        assert (
            s.settings.economics.screening_harm_decrement
            == settings.economics.screening_harm_decrement * (0.5, 1)[harms]
        )
        assert s.settings.economics.stage_utility_decrements == tuple(
            v * (0.8, 1.2)[harms] for v in settings.economics.stage_utility_decrements
        )
        assert (
            s.settings.models[B].definition.model_dump()["target"]
            == 0.75 + (-0.05, 0.05)[accuracy]
        )
        assert s.settings.models[A] == settings.models[A]
        assert s.settings.disease.lmp_fraction == settings.disease.lmp_fraction


def test_unavailable_settings_are_recorded_without_clipping_or_rounding():
    settings = scenario_settings(
        **{
            "disease.lmp_fraction": 0.9,
            "sensitivity.disease_tests": ["lmp_fraction", "lmp_duration"],
            "sensitivity.disease_factors": [1.2],
            "sensitivity.lmp_duration_factors": [0.6],
            "sensitivity.treatment_tests": ["all"],
            "sensitivity.treatment_factors": [2],
            "sensitivity.quality_of_life_tests": [],
            "sensitivity.accuracy_changes": [0.3],
        }
    )
    scenarios = expand_scenarios(settings)[1:]
    assert len(scenarios) == 4
    assert all(s.settings is None and s.reason for s in scenarios)
    assert any("six-month" in s.reason for s in scenarios if s.reason)
    assert scenarios[0].changes[0].scenario == 1.08


def test_no_eligible_models_and_explicit_scalar_grid():
    raw = scenario_settings().model_dump(mode="json")
    raw.update(
        strategies=["conventional"], models={}, reference="conventional", analyses="all"
    )
    settings = Settings.model_validate(raw)
    scenarios = expand_scenarios(settings)
    assert len({s.run_id for s in scenarios if s.settings} - {"baseline"}) == 25
    assert all(
        s.reason == "No selected nonreference prediction models"
        for s in scenarios
        if s.area == "accuracy"
    )
    explicit = expand_scenarios(
        scenario_settings(
            **{
                "sensitivity.areas": ["accuracy"],
                "sensitivity.targets": [0.62, 0.75, 1.1],
            }
        )
    )
    assert [s.changes[0].scenario for s in explicit[1:]] == [0.62, 0.75, 1.1]
    assert explicit[2].run_id == "baseline"
    assert explicit[3].settings is None


@pytest.mark.parametrize(
    "vertices",
    [
        ((0, 0), (1, 1)),
        ((0, 0), (0.2, 0.6), (1, 1)),
        ((0, 0), (0.3, 0.1), (0.3, 0.7), (0.8, 0.7), (1, 1)),
    ],
)
def test_roc_derivation_target_steps_and_stronger_weaker_order(vertices):
    original = ROCCurve(vertices)
    unchanged, p = derive_roc(original, original.auc)
    assert unchanged is original and p == 1
    weak, low = derive_roc(original, original.auc - 0.05)
    strong, high = derive_roc(original, original.auc + 0.05)
    assert weak.auc == pytest.approx(original.auc - 0.05, abs=1e-8)
    assert strong.auc == pytest.approx(original.auc + 0.05, abs=1e-8)
    assert low < 1 < high
    assert len(weak.vertices) == len(strong.vertices) == len(vertices) * 2 - 1
    assert all(
        a[0] <= b[0] and a[1] >= b[1]
        for a, b in zip(strong.vertices, weak.vertices, strict=True)
    )
    assert derive_roc(original, original.auc + 0.05) == (strong, high)
    if len(vertices) == 5:
        assert strong.vertices[2][0] == strong.vertices[4][0]
        assert strong.vertices[4][1] == strong.vertices[6][1]
    for curve in (weak, strong):
        for x, y in curve.vertices:
            assert 0 <= x <= 1 and 0 <= y <= 1


def test_roc_unreachable_targets_and_source_preservation():
    for curve, target in [
        (ROCCurve(((0, 0), (0, 1), (1, 1))), 0.95),
        (ROCCurve(((0, 0), (1, 0), (1, 1))), 0.05),
    ]:
        with pytest.raises(ValueError, match="unreachable"):
            derive_roc(curve, target)
    settings, _ = load_settings(ROC, {"sensitivity.areas": ["accuracy"]})
    spec = settings.model_definition(D)
    assert isinstance(spec, ROCDefinition)
    original_bytes = Path(spec.curve_path).read_bytes()
    original = load_roc(spec, settings.prediction.endpoint)
    scenarios = expand_scenarios(settings)
    for s in scenarios:
        assert s.settings is not None
        assert s.settings.models[C] == settings.models[C]
        variant = s.settings.model_definition(D)
        assert isinstance(variant, ROCDefinition)
        source = load_roc(variant, settings.prediction.endpoint)
        assert source.original_bytes == original_bytes
        assert source.source_sha256 == original.source_sha256
        assert variant.source == spec.source
        if s.run_id != "baseline":
            assert source.transformation is not None
            assert source.curve.auc == pytest.approx(
                source.transformation.requested_auc, abs=1e-8
            )
    assert Path(spec.curve_path).read_bytes() == original_bytes
    raw = spec.model_dump()
    raw["variant"] = {"requested_auc": 0.75, "source_sha256": original.source_sha256}
    with pytest.raises(ValueError, match="source hash"):
        load_roc(
            ROCDefinition.model_validate(raw),
            "incident_onset",
            original_bytes.replace(b"0.6", b"0.5"),
        )


def test_cache_dependencies_follow_scenario_mechanisms():
    settings = scenario_settings()
    baseline = fingerprints(settings)
    for area, changed in (
        ("quality_of_life", {"valuation", "presentation"}),
        (
            "accuracy",
            {
                "models",
                "scores",
                "predictions",
                "branches",
                "valuation",
                "presentation",
                f"branch:{B}",
            },
        ),
        (
            "treatment",
            {
                "clinical_calibration",
                "branches",
                "valuation",
                "presentation",
                f"branch:{A}",
                f"branch:{B}",
            },
        ),
        ("disease", set(baseline)),
    ):
        scenario = next(
            s
            for s in expand_scenarios(settings)
            if s.area == area and s.run_id != "baseline"
        )
        assert scenario.settings is not None
        keys = fingerprints(scenario.settings)
        assert {key for key in baseline if baseline[key] != keys[key]} == changed


def test_scenario_order_changes_no_scientific_identity():
    settings = scenario_settings()
    reordered = settings.sensitivity.model_copy(
        update={"areas": tuple(reversed(settings.sensitivity.areas))}
    )
    original = {s.scenario_id: s for s in expand_scenarios(settings)}
    changed = {
        s.scenario_id: s
        for s in expand_scenarios(
            settings.model_copy(update={"sensitivity": reordered})
        )
    }
    assert original.keys() == changed.keys()
    for key in original:
        assert original[key].changes == changed[key].changes
        assert original[key].run_id == changed[key].run_id
    # Expansion consumes no scientific draws.
    state = np.random.get_state()
    expand_scenarios(settings)
    assert all(
        np.array_equal(a, b) for a, b in zip(state, np.random.get_state(), strict=True)
    )
