"""Independent numerical examples for Model W's cure-mixture procedure."""

from pathlib import Path

import pytest

from riskonomix.config import load_settings
from riskonomix.inputs import load_inputs
from riskonomix.treatment import (
    fit_cures,
    regimen_for,
    solve_mixture,
    treatment_survival,
)

CONFIG = Path(__file__).resolve().parents[1] / "config/verification/sanity_check.toml"


@pytest.mark.parametrize(
    "subtype,effect",
    [
        ("ER-HER2-", 0.67),
        ("ER+HER2-", 0.469),
        ("ER-HER2+", 0.5226),
        ("ER+HER2+", 0.36582),
    ],
)
def test_most_effective_component_effects(subtype, effect):
    settings = load_settings(CONFIG)[0]
    for age in (30, 80):
        regimen, result = regimen_for("localized", subtype, age, settings)
        assert result == pytest.approx(effect)
        assert "chemotherapy" in regimen
        assert ("trastuzumab" in regimen) == subtype.endswith("HER2+")
    assert regimen_for("in_situ", subtype, 40, settings)[1] == (
        0.7 if subtype.startswith("ER+") else 1
    )
    assert regimen_for("distant", subtype, 40, settings)[1] == (
        0.8 if subtype.endswith("HER2+") else 1
    )


def test_independent_cure_mixture_and_cancer_only_treatment():
    # C=.9, U=.3, target=.6 implies equal mixture of cured and uncured.
    assert solve_mixture(0.9, 0.3, 0.6, 1e-12) == pytest.approx((0.5, "interior", 0))
    # Background survival .9 and cancer survival .64 give .576 all-cause survival.
    # Halving cancer hazard raises cancer survival to .8, retaining .9 background.
    target = treatment_survival(0.576, 0.5, 0.9)
    assert target == pytest.approx(0.72)
    assert treatment_survival(0.576, 0, 0.9) == 0.9
    assert treatment_survival(0.576, 1, 0.9) == pytest.approx(0.576)
    fit, status, residual = solve_mixture(0.95, 0.2, target, 1e-12)
    assert status == "interior"
    assert fit == pytest.approx((target - 0.2) / 0.75)
    assert residual == pytest.approx(0, abs=1e-14)


def test_boundary_and_unidentified_fits_are_explicit():
    assert solve_mixture(0.9, 0.3, 0.2, 1e-12) == pytest.approx(
        (0, "lower_boundary", 0.1)
    )
    assert solve_mixture(0.9, 0.3, 0.99, 1e-12) == pytest.approx(
        (1, "upper_boundary", -0.09)
    )
    assert solve_mixture(0.9, 0.9, 0.9, 1e-12) == (None, "unidentified_mixture", None)


@pytest.mark.integration
def test_insufficient_reference_support_fails_without_fallback():
    settings = load_settings(
        CONFIG,
        {"clinical_calibration.reference_tumors": 1, "execution.progress": False},
    )[0]
    result = fit_cures(settings, load_inputs())
    assert not result.success
    failed = next(c for c in result.cells if not c.success)
    assert failed.cure is None and failed.reason == "no_reference_diagnoses"
    age = {"25-39": 30, "40-49": 45, "50-59": 55, "60-69": 65, "70+": 75}[
        failed.age_group
    ]
    size = {"<2": 1, "2-5": 3, ">5": 6}[failed.size_group]
    with pytest.raises(ValueError, match="Undefined clinical cure fit"):
        result.probability(failed.stage, age, size, failed.subtype)


@pytest.mark.integration
def test_terminal_diagnoses_are_not_fully_curable_reference_patients():
    from dataclasses import replace

    settings = load_settings(
        CONFIG,
        {"clinical_calibration.reference_tumors": 400, "execution.progress": False},
    )[0]
    data = load_inputs()
    # With no background death and a memoryless distant survival law, an alive
    # distant diagnosis has exactly S(10) remaining survival at every diagnosis age.
    # Terminal diagnoses cannot dilute that conditional survival estimate.
    data = replace(
        data,
        mortality=((0.0,) * 120,) * 101,
        symptoms=((0.3,) * 8,) * 2,
        curves=(tuple(0.75**year for year in range(1, 21)),) * 180,
    )
    model = fit_cures(settings, data)
    distant = [c for c in model.cells if c.stage == "distant" and c.calculation_defined]
    assert distant and sum(c.terminal_diagnosis_weight for c in distant) > 0
    for cell in distant:
        assert (
            cell.treated_target is not None
            and cell.residual is not None
            and cell.uncured_survival is not None
        )
        assert cell.fully_cured_survival == pytest.approx(1)
        assert cell.uncured_survival == pytest.approx(0.75**10)
        assert cell.baseline_cure == pytest.approx(0, abs=1e-10)
        assert cell.baseline_target_matched
        assert cell.achieved_survival == pytest.approx(
            cell.treated_target + cell.residual
        )
        assert cell.raw_cure == pytest.approx(
            (cell.treated_target - cell.uncured_survival) / (1 - cell.uncured_survival)
        )


@pytest.mark.integration
def test_conditional_survival_matches_direct_fixed_clock_simulation():
    from dataclasses import replace

    import numpy as np

    from riskonomix.clinical import Episode, cancer_death_age
    from riskonomix.inputs import survival

    data = load_inputs()
    episode = Episode(0, 49, 0.12, False, 5, 49, None, 0.5, 0.5, 0.5, ())
    subtype = "ER+HER2-"
    from riskonomix.survival_model import prepare_survival

    model = prepare_survival(load_settings(CONFIG)[0], data)
    # Use a known non-memoryless law, independently of fitted source parameters.
    curve = tuple(float(np.exp(-((year / 12) ** 2))) for year in range(1, 21))
    model = replace(
        model,
        components=tuple(
            replace(component, annual_uncured=curve)
            if component.subtype == subtype and component.age_group == "under50"
            else component
            for component in model.components
        ),
    )
    draws = np.random.default_rng(981).random(100000)
    deadlines = np.array(
        [
            cancer_death_age(
                replace(episode, survival_draw=float(u)), subtype, model, 0.5
            )
            for u in draws
        ]
    )
    # Diagnosis at 50 conditions on survival from distant progression at 49.
    observed = np.mean(deadlines[deadlines > 50] > 60)
    expected = survival(curve, 11) / survival(curve, 1)
    assert observed == pytest.approx(expected, abs=0.005)
    assert abs(expected - survival(curve, 10)) > 0.02
