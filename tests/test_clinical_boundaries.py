"""Boundary ordering, terminal diagnosis and screen attendance contracts."""

import pytest
from helpers import SANITY
from test_clinical import branch, changed, input_fixture, woman

from riskonomix.config import load_settings


@pytest.fixture
def film_settings():
    return load_settings(
        SANITY,
        {
            "detection.mechanism": "registry_2013_film",
            "density.mechanism": "none",
            "detection_calibration.screening_start_age": 25.0,
            "detection_calibration.screening_stop_age": 84.0,
        },
    )[0]


def clinical_labels(result, time):
    labels = []
    for row in result["clinical_events"]:
        if row["time"] != time:
            continue
        label = row["event"]
        if label == "screen":
            label += f":{row['result']}"
        elif label == "diagnosis":
            label += ":terminal" if row["terminal"] else f":{row['mode']}"
        if label != "cure":  # cure is represented by the decision after treatment.
            labels.append(label)
    return labels


@pytest.mark.parametrize("screen,cure", [(0, 1), (1, 0), (1, 1)])
def test_death_boundary_routes_and_actual_ledgers(film_settings, screen, cure):
    settings = changed(film_settings, screening={"start_age": 51})
    result = branch(
        woman(onset=49.5, distant_age=50),
        settings,
        cure=cure,
        data=input_fixture(screen=screen),
    )
    expected = (
        ["screen:true_positive", "diagnosis:screen"]
        if screen
        else ["screen:false_negative", "diagnosis:terminal", "death"]
    )
    assert clinical_labels(result, 1.0) == expected
    if not screen:
        assert not any(e["resource"] == "treatment" for e in result["resource_events"])
    elif cure:
        assert result["clinical_outcomes"][0]["death_cause"] == "censored"
    else:
        assert result["clinical_outcomes"][0]["end_time"] == 1.5


@pytest.mark.parametrize("censor", [False, True])
def test_precedence_prevents_living_events(film_settings, censor):
    history = woman(onset=None, other_death_age=55 if censor else 50)
    result = branch(history, film_settings)
    time = 5.0 if censor else 0.0
    assert clinical_labels(result, time) == ["censoring" if censor else "death"]
    assert result["clinical_outcomes"][0]["death_cause"] == (
        "censored" if censor else "other"
    )
    assert all(row["time"] < time for row in result["resource_events"])


@pytest.mark.parametrize("attendance,specificity", [(0, 1), (1, 0), (1, 1)])
def test_non_cancer_screen_routes(film_settings, attendance, specificity):
    settings = changed(film_settings, detection={"attendance": attendance})
    result = branch(
        woman(onset=None), settings, data=input_fixture(specificity=specificity)
    )
    expected = (
        ["nonattendance"]
        if not attendance
        else ["screen:true_negative" if specificity else "screen:false_positive"]
    )
    assert clinical_labels(result, 0.0) == expected
    assert not any(row["event"] == "diagnosis" for row in result["clinical_events"])
