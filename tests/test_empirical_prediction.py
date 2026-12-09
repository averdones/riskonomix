"""Contracts for observed-score sampling and analytic Gaussian reconstruction."""

from dataclasses import asdict

import numpy as np
import pytest
from scipy.special import ndtr, ndtri

from riskonomix.config import (
    EmpiricalDefinition,
    ROCSource,
)
from riskonomix.empirical import (
    EmpiricalGenerator,
    construction_from_dict,
    load_empirical,
)
from riskonomix.prediction import Endpoint, GaussianAUCGenerator


@pytest.fixture
def empirical_spec(tmp_path):
    path = tmp_path / "scores.csv"
    path.write_text(
        "outcome,score,count\ncase,0.03,1\ncase,0.06,1\ncontrol,0.01,1\ncontrol,0.03,1\n"
    )
    return EmpiricalDefinition(
        label="Observed scores",
        generator="empirical_scores",
        scores_path=str(path),
        prediction_horizon_years=10,
        evaluation_horizon_years=10,
        acknowledge_transport=False,
        transport_rationale="",
        source=ROCSource(
            score_description="Case/control score frequencies",
            endpoint="incident_onset",
            case_definition="incident_by_horizon_before_competing_death",
            control_definition="event_free_or_competing_death",
            competing_death="control",
            censoring_method="exclude_incomplete",
            citation="Fixture",
            population="Fixture",
            origin="author_supplied",
            definition_notes="",
        ),
    )


def test_empirical_scores_preserve_observed_support_weights_and_ties(empirical_spec):
    source = load_empirical(empirical_spec)
    assert source.theoretical_auc == 0.875
    generator = EmpiricalGenerator(
        model_id="model", bootstrap_samples=10, confidence=0.95, tie_tolerance=1e-8
    )
    state = generator.construct(source)
    assert construction_from_dict(asdict(state)) == state
    u = np.array([0.125, 0.375, 0.625, 0.875])
    for status, expected in (
        ("incident", [0.03, 0.03, 0.06, 0.06]),
        ("event_free", [0.01, 0.01, 0.03, 0.03]),
        ("competing_death", [0.01, 0.01, 0.03, 0.03]),
        ("occult", [0.01, 0.03, 0.03, 0.06]),
        ("incomplete", [0.01, 0.03, 0.03, 0.06]),
        ("resolved", [0.01, 0.03, 0.03, 0.06]),
    ):
        endpoints = tuple(Endpoint(str(i), status, 5, 0) for i in range(4))
        np.testing.assert_array_equal(generator.predict(endpoints, u, state), expected)
    assert state.rates(0.03) == (0.5, 1.0)


@pytest.mark.parametrize(
    "body",
    [
        "outcome,score,count\ncase,0.2,1\n",
        "outcome,score,count\ncase,nan,1\ncontrol,0.2,1\n",
        "outcome,score,count\ncase,0.2,0\ncontrol,0.2,1\n",
        "outcome,score,count\ncase,0.2,1.5\ncontrol,0.2,1\n",
        "outcome,score,count\ncase,0.2,1\ncontrol,0.2,1\ncontrol,0.2,1\n",
    ],
)
def test_invalid_empirical_sources_fail(empirical_spec, body):
    with pytest.raises(ValueError):
        load_empirical(empirical_spec, body.encode())


@pytest.mark.parametrize("auc", [0.45, 0.5, 0.503, 0.7, 0.85])
def test_analytic_auc_uses_population_relationship_not_sample_target(auc):
    generator = GaussianAUCGenerator(
        model_id="model", target=auc, noise_sd=2, construction="analytic"
    )
    endpoints = (
        Endpoint("case", "incident", 4, 0.5),
        Endpoint("control", "event_free", 10, 0),
        Endpoint("occult", "occult", 0, 0),
    )
    noise = np.array([10.0, -10.0, 0.0])
    state = generator.fit(endpoints, noise)
    assert state.success and state.trace == ()
    assert state.achieved == 1.0
    assert ndtr(state.coefficient / (np.sqrt(2) * 2)) == pytest.approx(auc)
    scores = generator.predict(endpoints, noise, state)
    assert scores[2] == 0  # Midpoint excluded-status law remains unchanged.
    assert state.coefficient == pytest.approx(np.sqrt(2) * 2 * ndtri(auc))


def test_analytic_auc_constructs_without_calibration_case_support():
    generator = GaussianAUCGenerator(
        model_id="model", target=0.503, construction="analytic"
    )
    state = generator.fit([Endpoint("control", "event_free", 10, 0)], [0.0])
    assert state.success and state.achieved is None
    validation = generator.validate(
        [Endpoint("control", "event_free", 10, 0)], [0.0], state
    )
    assert validation.valid is False and validation.achieved is None


@pytest.mark.parametrize(
    ("name", "covariates"),
    [("empirical_pooled", False), ("empirical_age_density", True)],
)
def test_packaged_empirical_templates_are_valid_uploads(name, covariates):
    from importlib.resources import files

    from riskonomix.empirical import validate_empirical_file

    content = files("riskonomix").joinpath(f"data/templates/{name}.csv").read_bytes()
    assert bool(validate_empirical_file(content).covariates) == covariates


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"outcome,score\ncase,0.1\n", "header outcome,score,count"),
        (b"outcome,score,count\ncase,0.1,1.5\n", "row 2: score must be a number"),
        (b"outcome,score,count\ncase,0.1,2\npatient,0.2,1\n", "row 3: outcome"),
        (b"outcome,score,count\ncase,0.1\n", "row 2: expected exactly 3 columns"),
    ],
)
def test_empirical_upload_errors_name_the_row_and_expected_format(content, message):
    from riskonomix.empirical import validate_empirical_file

    with pytest.raises(ValueError, match=message):
        validate_empirical_file(content)
