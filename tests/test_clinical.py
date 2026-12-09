"""Deterministic patient fixtures exercise episode, survival and timing contracts."""

from dataclasses import FrozenInstanceError, asdict, replace
from pathlib import Path

import numpy as np
import pytest
from scipy.integrate import quad

import riskonomix.clinical as clinical
from riskonomix.clinical import (
    Episode,
    History,
    Tumor,
    annual_to_cycle,
    assign_subtype,
    cancer_death_age,
    endpoint_for,
    gompertz,
    nodal_mean,
    prepare_candidate,
    simulate_branch,
)
from riskonomix.config import Settings, load_settings
from riskonomix.inputs import AGE_GROUPS, SIZE_GROUPS, SUBTYPES, load_inputs
from riskonomix.randomness import rng_for, uniform
from riskonomix.treatment import CureCell, CureModel

CONFIG = (
    Path(__file__).resolve().parents[1]
    / "config"
    / "verification"
    / "sanity_check.toml"
)


@pytest.fixture
def settings():
    return load_settings(
        CONFIG,
        {
            "detection.mechanism": "registry_2013_film",
            "density.mechanism": "none",
            "detection_calibration.screening_start_age": 25.0,
            "detection_calibration.screening_stop_age": 84.0,
        },
    )[0]


def changed(settings, **sections):
    data = settings.model_dump()
    for section, values in sections.items():
        data[section].update(values)
    return Settings.model_validate(data)


def woman(
    *, onset=50.5, followup=55.0, distant_age=None, survival_draw=0.5, **overrides
):
    episodes = ()
    if onset is not None:
        trajectory = tuple(
            Tumor(
                onset + j * 0.5,
                0.2 if j == 0 else 2.0,
                5 if distant_age is not None and onset + j * 0.5 >= distant_age else 0,
                "distant"
                if distant_age is not None and onset + j * 0.5 >= distant_age
                else "in_situ"
                if j == 0
                else "localized",
                False,
            )
            for j in range(round((100 - onset) / 0.5) + 1)
        )
        episodes = (
            Episode(
                0,
                onset,
                0.12,
                False,
                0,
                distant_age,
                None,
                0.5,
                survival_draw,
                0.5,
                trajectory,
            ),
        )
    draws = (0.5,) * 161
    history = History(
        "evaluation:0:fixture",
        "evaluation",
        0,
        0,
        50.0,
        followup,
        None,
        None,
        True,
        episodes,
        draws,
        draws,
        draws,
        draws,
    )
    return replace(history, **overrides)


def input_fixture(*, screen=1.0, symptom=0.0, specificity=1.0, mortality=None):
    data = load_inputs()
    # A known survival curve makes draw=0.5 correspond to exactly one year.
    curve = tuple(0.5**year for year in range(1, 21))
    changes = {
        "screening": ((screen,) * 6,) * 4,
        "symptoms": ((symptom,) * 8,) * 2,
        "specificity": ((specificity,) * 4,) * 4,
        "curves": (curve,) * 180,
    }
    if mortality is not None:
        changes["mortality"] = ((mortality * 100000,) * 120,) * 101
    return replace(data, **changes)


def cure_model(value):
    return CureModel(
        tuple(
            CureCell(
                stage,
                age,
                size,
                subtype,
                1,
                1,
                1.0,
                1.0,
                1.0,
                0.0,
                value,
                value,
                1.0,
                value,
                value,
                "interior",
                "interior",
                0.0,
                0.0,
                True,
                None,
                0.0,
                value,
                value,
                value,
                value,
                0.0,
                True,
                value in (0, 1),
                True,
                True,
                "interior",
                0.0,
            )
            for stage in ("in_situ", "localized", "regional", "distant")
            for age in AGE_GROUPS
            for size in SIZE_GROUPS
            for subtype in SUBTYPES
        )
    )


def branch(history, settings, *, score=2.0, strategy="model_a", cure=0, data=None):
    return simulate_branch(
        history,
        strategy,
        score,
        (0.0, 1.0),
        settings,
        data or input_fixture(),
        cure_model(cure),
    )


def events(result, kind):
    return [item for item in result["clinical_events"] if item["event"] == kind]


def test_other_death_precedes_screening_and_stops_health(settings):
    result = branch(woman(onset=None, other_death_age=51.0), settings)
    assert [row["time"] for row in events(result, "screen")] == [0.0]
    assert [row["end"] for row in result["health_intervals"]] == [0.5, 1.0]
    assert all(row["time"] < 1.0 for row in result["resource_events"])
    assert events(result, "death")[0]["time"] == 1.0


def test_death_at_entry_has_no_living_events(settings):
    result = branch(woman(onset=None, other_death_age=50.0), settings)
    assert (
        not result["resource_events"]
        and not result["health_intervals"]
        and not result["harms"]
    )
    assert [event["event"] for event in result["clinical_events"]] == ["death"]


def test_censoring_precedes_same_boundary_screen_or_death(settings):
    result = branch(woman(onset=None, other_death_age=55), settings)
    assert result["clinical_outcomes"][0]["death_cause"] == "censored"
    assert not events(result, "death")
    assert events(result, "censoring")[0]["time"] == 5.0
    assert sum(row["end"] - row["start"] for row in result["health_intervals"]) == 5
    assert all(row["time"] < 5 for row in result["resource_events"])


def test_screen_cannot_see_future_onset(settings):
    history = woman()
    result = branch(history, settings)
    assert events(result, "screen")[0]["result"] == "true_negative"
    assert events(result, "onset")[0]["time"] == 0.5
    assert history.tumor_at(50.5).diameter == 0.2
    assert events(result, "diagnosis")[0]["time"] == 1.0


def test_shared_immutable_histories_and_fresh_branches(settings):
    history = woman()
    before = asdict(history)
    a, b = branch(history, settings, score=-1), branch(history, settings)
    assert events(a, "diagnosis")[0]["time"] == 3.0
    assert events(b, "diagnosis")[0]["time"] == 1.0
    assert asdict(history) == before
    assert branch(history, settings, score=-1) == a
    assert History.from_dict(history.to_dict()) == history
    with pytest.raises(FrozenInstanceError):
        history.episodes[0].growth = 5
    with pytest.raises(FrozenInstanceError):
        history.episodes[0].trajectory[0].diameter = 5


def test_cure_cancels_death_and_untreated_progression(settings):
    history = woman(distant_age=51.0)
    uncured, cured = branch(history, settings), branch(history, settings, cure=1)
    assert uncured["clinical_outcomes"][0]["death_cause"] == "cancer"
    assert uncured["clinical_outcomes"][0]["end_time"] == 2
    assert cured["clinical_outcomes"][0]["death_cause"] == "censored"
    assert not events(cured, "death") and not events(cured, "distant_clock")
    assert [row["time"] for row in events(cured, "screen")] == [0, 1]
    assert all(row["state"] == "cured" for row in cured["health_intervals"][2:])


def test_diagnosis_does_not_restart_survival(settings):
    history = woman(distant_age=51, survival_draw=0.875)
    early, late = branch(history, settings), branch(history, settings, score=-1)
    assert early["clinical_outcomes"][0]["diagnosis_time"] == 1
    assert late["clinical_outcomes"][0]["diagnosis_time"] == 3
    assert (
        early["clinical_outcomes"][0]["end_time"]
        == late["clinical_outcomes"][0]["end_time"]
        == 4
    )
    assert len(events(late, "distant_clock")) == 1


def test_true_positive_screen_precedes_death_check_and_can_cure(settings):
    # First screen at 51 coincides with potential BC death; no prior diagnosis.
    settings = changed(settings, screening={"start_age": 51})
    history = woman(onset=49.5, distant_age=50)
    untreated = branch(history, settings, cure=0)
    rescued = branch(history, settings, cure=1)
    assert events(untreated, "diagnosis")[0]["time"] == 1
    assert untreated["clinical_outcomes"][0]["end_time"] == 1.5
    assert rescued["clinical_outcomes"][0]["death_cause"] == "censored"


def test_negative_screen_then_forced_terminal_diagnosis_and_death(settings):
    settings = changed(settings, screening={"start_age": 51})
    result = branch(
        woman(onset=49.5, distant_age=50),
        settings,
        cure=1,
        data=input_fixture(screen=0),
    )
    at_death = [row for row in result["clinical_events"] if row["time"] == 1]
    assert [row["event"] for row in at_death] == ["screen", "diagnosis", "death"]
    assert [row["boundary_order"] for row in at_death] == sorted(
        row["boundary_order"] for row in at_death
    )
    diagnosis = events(result, "diagnosis")[0]
    assert diagnosis["terminal"] and not diagnosis["cured"]
    assert diagnosis["cure_probability"] == 0
    assert not [
        row for row in result["resource_events"] if row["resource"] == "treatment"
    ]
    assert events(result, "distant_clock")[0]["potential_cancer_death_age"] == 51


def test_symptoms_and_attendance_are_separate_from_sensitivity(settings):
    result = branch(
        woman(), settings, score=-1, data=input_fixture(screen=0, symptom=1)
    )
    assert result["clinical_outcomes"][0]["diagnosis_time"] == 0.5
    assert result["clinical_outcomes"][0]["diagnosis_mode"] == "symptom"
    history = woman(onset=49.5)
    absent = branch(history, changed(settings, detection={"attendance": 0}))
    missed = branch(history, settings, data=input_fixture(screen=0))
    assert not events(absent, "screen") and events(absent, "nonattendance")
    assert all(row["result"] == "false_negative" for row in events(missed, "screen"))
    assert missed["clinical_outcomes"][0]["diagnosis_time"] is None


def test_false_positive_workup_does_not_create_cancer(settings):
    settings = changed(settings, detection={"false_positive_biopsy_probability": 1})
    result = branch(woman(onset=None), settings, data=input_fixture(specificity=0))
    assert all(row["result"] == "false_positive" for row in events(result, "screen"))
    assert any(
        row["resource"] == "workup_false_biopsy" for row in result["resource_events"]
    )
    assert not events(result, "diagnosis") and not events(result, "onset")
    assert {row["kind"] for row in result["harms"]} == {"screening", "diagnostic"}


def test_diagnosis_specific_subtype_draw_and_hidden_assignment(settings):
    data = replace(
        input_fixture(),
        subtypes=tuple(
            (1.0, 0.0, 0.0, 0.0) if i % 2 == 0 else (0.0, 0.0, 0.0, 1.0)
            for i in range(8)
        ),
    )
    history = woman(distant_age=51)
    e = history.episodes[0]
    assert assign_subtype(e, e.trajectory[1], True, data) == "ER+HER2+"
    assert assign_subtype(e, e.trajectory[1], False, data) == "ER-HER2-"
    early = branch(history, settings, data=data)
    late = branch(history, settings, data=data, score=-1)
    assert events(early, "diagnosis")[0]["subtype"] == "ER+HER2+"
    assert events(late, "distant_clock")[0]["subtype"] == "ER-HER2-"
    assert events(late, "diagnosis")[0]["subtype"] == "ER-HER2-"


def test_interval_subtype_window_uses_attended_screen(settings):
    data = replace(
        input_fixture(screen=0, symptom=1),
        subtypes=tuple(
            (1.0, 0.0, 0.0, 0.0) if i % 2 == 0 else (0.0, 0.0, 0.0, 1.0)
            for i in range(8)
        ),
    )
    result = branch(woman(onset=53.5), settings, score=-1, data=data)
    assert events(result, "diagnosis")[0]["subtype"] == "ER+HER2+"
    absent = branch(
        woman(onset=53.5), changed(settings, detection={"attendance": 0}), data=data
    )
    assert events(absent, "diagnosis")[0]["subtype"] == "ER-HER2-"


class FixedRandom:
    def random(self, size):
        return np.zeros(size)

    def gamma(self, shape, scale):
        return 0.12

    def poisson(self, mean):
        return 0


def test_regression_restores_eligibility_and_episode_keys(settings, monkeypatch):
    monkeypatch.setattr(clinical, "rng_for", lambda *args: FixedRandom())
    monkeypatch.setattr(clinical, "uniform", lambda *args: 0.0)
    history = prepare_candidate(
        settings, "evaluation", 0, 0, input_fixture(mortality=0)
    )
    assert history.eligible and len(history.episodes) > 1
    for before, after in zip(history.episodes, history.episodes[1:], strict=False):
        assert before.lmp and after.lmp
        assert before.regression_age is not None
        assert after.onset_age == before.regression_age + 0.5
        assert after.episode_id == before.episode_id + 1
    assert history.episodes[0].onset_age == 20.5
    assert (
        history.episodes[0].trajectory[0].diameter
        == settings.disease.initial_diameter_cm
    )


def test_resolved_preentry_tumor_allows_later_incident_endpoint(settings):
    e = replace(
        woman(onset=40).episodes[0],
        lmp=True,
        regression_age=41,
        trajectory=(
            Tumor(40, 0.2, 0, "in_situ", False),
            Tumor(40.5, 0.3, 0, "in_situ", False),
            Tumor(41, 0, 0, "in_situ", True),
        ),
    )
    second = replace(woman(onset=55).episodes[0], episode_id=1)
    history = woman(onset=None, episodes=(e, second), followup=100)
    assert endpoint_for(history, settings).status == "incident"
    assert endpoint_for(history, settings).time == 5
    assert (
        endpoint_for(replace(history, episodes=(e,)), settings).status == "event_free"
    )


def test_preentry_diagnosis_excludes_candidate(settings, monkeypatch):
    monkeypatch.setattr(clinical, "rng_for", lambda *args: FixedRandom())
    monkeypatch.setattr(clinical, "uniform", lambda *args: 0.0)
    h = prepare_candidate(
        settings, "evaluation", 0, 0, input_fixture(symptom=1, mortality=0)
    )
    assert h.preentry_diagnosis_age == 20.5 and not h.eligible
    with pytest.raises(ValueError, match="eligible entry"):
        branch(h, settings)


def test_background_death_preempts_onset(settings):
    h = prepare_candidate(settings, "evaluation", 0, 0, input_fixture(mortality=1))
    assert h.other_death_age == 20.5 and not h.episodes and not h.eligible


def test_minimum_cycle_survival_and_age_at_distant(settings):
    data = load_inputs()
    e = replace(woman(distant_age=51).episodes[0], survival_draw=0.0)
    from riskonomix.survival_model import prepare_survival

    assert (
        cancer_death_age(e, "ER+HER2+", prepare_survival(settings, data), 0.5) == 51.5
    )


@pytest.mark.parametrize(
    ("onset", "death", "followup", "status", "time", "signal"),
    [
        (None, None, 100, "event_free", 10, 0),
        (55, None, 100, "incident", 5, 11 / 21),
        (60, None, 100, "incident", 10, 1 / 21),
        (60.5, None, 100, "event_free", 10, 0),
        (None, 55, 100, "competing_death", 5, 0),
        (55, 55, 100, "competing_death", 5, 0),
        (56, 55, 100, "competing_death", 5, 0),
        (None, None, 55, "incomplete", 5, 0),
        (54, None, 55, "incident", 4, 13 / 21),
        (50, None, 100, "occult", 0, 0),
        (49, None, 100, "occult", 0, 0),
    ],
)
def test_endpoint_statuses_and_competing_ties(
    settings, onset, death, followup, status, time, signal
):
    endpoint = endpoint_for(
        woman(onset=onset, followup=followup, other_death_age=death), settings
    )
    assert endpoint.status == status
    assert endpoint.time == time
    assert endpoint.signal == pytest.approx(signal)


def test_monthly_nodal_integral_matches_independent_adaptive_quadrature(settings):
    disease = settings.disease
    month0, month1, growth = 6, 12, 0.12

    def volume(month):
        return (
            np.pi
            / 6
            * (disease.nodal_diameter_multiplier * gompertz(month, growth, disease))
            ** 3
        )

    integral = quad(volume, month0, month1, epsabs=1e-10)[0]
    b1, b2, b3 = disease.nodal_coefficients
    expected = b1 * 6 + b2 * integral + b3 * (volume(month1) - volume(month0))
    assert nodal_mean(month0, month1, growth, disease) == pytest.approx(
        expected, rel=1e-7
    )
    assert nodal_mean(month0, month1, growth, disease) > 0


def test_probability_conversion_and_random_process_separation():
    assert annual_to_cycle(0) == 0
    assert annual_to_cycle(1) == 1
    assert annual_to_cycle(0.19) == pytest.approx(0.1)
    with pytest.raises(ValueError, match="Annual probability"):
        annual_to_cycle(1.1)
    keys = ("evaluation", 1, 5, "screening", 4)
    assert uniform(123, *keys) == uniform(123, *keys)
    assert uniform(123, *keys) != uniform(123, "validation", *keys[1:])
    assert uniform(123, *keys) != uniform(123, *keys[:-2], "symptom", 4)
    np.testing.assert_array_equal(
        rng_for(123, *keys).random(10), rng_for(123, *keys).random(10)
    )
