"""Arithmetic and decision-analysis checks independent of clinical simulation."""

from dataclasses import replace

import numpy as np
import polars as pl
import pytest
from polars.testing import assert_frame_equal

from riskonomix import economics
from riskonomix.economics import (
    KEYS,
    ValuationSettings,
    analyze_outcomes,
    calculate_ceac,
    ceac_wtp_grid,
    efficiency_frontier,
    run_valuation_psa,
    value_ledgers,
)
from riskonomix.tables import records_frame


@pytest.fixture
def settings():
    return ValuationSettings(
        cost_discount_rate=0.1,
        health_discount_rate=0.1,
        event_costs={
            "screening": 100.0,
            "prediction": 10.0,
            "workup_false_imaging": 30.0,
        },
        age_bands=(50.0, 65.0, 75.0),
        true_workup_costs=(1.0, 2.0, 3.0, 4.0),
        false_biopsy_costs=(10.0, 20.0, 30.0, 40.0),
        stages=("in_situ", "localized", "regional", "distant"),
        treatment_costs=(100.0, 200.0, 300.0, 400.0),
        terminal_costs=(1000.0, 2000.0, 3000.0, 4000.0),
        annual_followup_costs=(20.0, 40.0, 60.0, 80.0),
        utility_ages=(20.0, 100.0),
        utility_values=(1.0, 1.0),
        stage_utility_decrements=(0.1, 0.1, 0.25, 0.4),
        stage_decrement_durations=(2.0, 2.0, 2.0, -1.0),
        harm_decrements={"screening": 0.2, "diagnostic": 0.3},
        utility_min=0.0,
        utility_max=1.0,
    )


def ledgers(
    events=(), intervals=(), harms=()
) -> tuple[pl.DataFrame, pl.DataFrame, pl.DataFrame]:
    base = {"replication": 0, "woman_id": "woman", "strategy": "model_a"}
    event_records = [
        {
            **base,
            "time": 0.0,
            "resource": "screening",
            "quantity": 1.0,
            "age": 50.0,
            "stage": None,
            **row,
        }
        for row in events
    ]
    interval_records = [
        {
            **base,
            "start": 0.0,
            "end": 0.5,
            "state": "healthy",
            "diagnosis_time": None,
            "diagnosis_stage": None,
            "age": 50.0,
            **row,
        }
        for row in intervals
    ]
    harm_records = [{**base, **row} for row in harms]
    return (
        records_frame("resource_events", event_records),
        records_frame("health_intervals", interval_records),
        records_frame("harms", harm_records),
    )


def test_event_boundary_and_health_midpoint_discount(settings):
    frames = ledgers(events=[{"time": 1.0}], intervals=[{"start": 1.0, "end": 1.5}])
    result = value_ledgers(*frames, settings)
    patient = result["patient_outcomes"].row(0, named=True)
    assert patient["cost_undiscounted"] == 100
    assert patient["cost"] == pytest.approx(100 / 1.1)
    assert patient["qaly_undiscounted"] == 0.5
    assert patient["qaly"] == pytest.approx(0.5 / 1.1**1.25)
    assert patient["life_years"] == pytest.approx(0.5 / 1.1**1.25)


def test_followup_and_treatment_decrement_overlap(settings):
    frames = ledgers(
        events=[{"time": 0.25, "resource": "treatment", "stage": "localized"}],
        intervals=[
            {
                "diagnosis_time": 0.25,
                "diagnosis_stage": "localized",
                "state": "localized",
            }
        ],
    )
    result = value_ledgers(*frames, settings)
    patient = result["patient_outcomes"].row(0, named=True)
    assert patient["qaly_undiscounted"] == pytest.approx(0.25 + 0.25 * 0.9)
    assert patient["cost_followup_undiscounted"] == 10
    assert patient["cost_followup"] == pytest.approx(10 / 1.1**0.375)
    assert patient["cost_treatment"] == pytest.approx(200 / 1.1**0.25)
    assert patient["cost"] == pytest.approx(
        patient["cost_followup"] + patient["cost_treatment"]
    )


def test_simultaneous_harms_are_clipped_after_overlap(settings):
    settings = replace(settings, harm_decrements={"screening": 0.8, "diagnostic": 0.8})
    frames = ledgers(
        intervals=[{}],
        harms=[
            {"start": 0.0, "end": 0.25, "kind": "screening"},
            {"start": 0.125, "end": 0.375, "kind": "diagnostic"},
        ],
    )
    patient = value_ledgers(*frames, settings)["patient_outcomes"].row(0, named=True)
    assert patient["qaly_undiscounted"] == pytest.approx(
        0.125 * 0.2 + 0.125 * 0.0 + 0.125 * 0.2 + 0.125
    )


def test_age_utility_step_and_clipping_integrate_exactly(settings):
    settings = replace(
        settings,
        utility_ages=(50.0, 50.25),
        utility_values=(0.0, 1.0),
        harm_decrements={"screening": 0.5},
    )
    frames = ledgers(
        intervals=[{}], harms=[{"start": 0.0, "end": 0.5, "kind": "screening"}]
    )
    patient = value_ledgers(*frames, settings)["patient_outcomes"].row(0, named=True)
    # The first quarter is clipped to zero; the second has utility 0.5.
    assert patient["qaly_undiscounted"] == pytest.approx(0.125)


def test_harms_after_death_do_not_accrue(settings):
    frames = ledgers(
        intervals=[{"end": 0.1}],
        harms=[{"start": 0.2, "end": 0.5, "kind": "screening"}],
    )
    patient = value_ledgers(*frames, settings)["patient_outcomes"].row(0, named=True)
    assert patient["qaly_undiscounted"] == 0.1


@pytest.mark.parametrize(
    "age,expected", [(49.9, 1), (50, 2), (64.9, 2), (65, 3), (75, 4)]
)
def test_workup_price_age_boundaries(settings, age, expected):
    frames = ledgers(events=[{"age": age, "resource": "workup_true"}], intervals=[{}])
    result = value_ledgers(*frames, settings)
    assert result["patient_outcomes"].row(0, named=True)["cost"] == expected


def test_setting_containers_are_recursively_immutable(settings):
    with pytest.raises(TypeError):
        settings.event_costs["screening"] = 9
    with pytest.raises(ValueError, match="one value per stage"):
        replace(settings, treatment_costs=(1,))


def outcome_frame(rows):
    result = []
    for replication, woman_id, strategy, cost, qaly in rows:
        result.append(
            {
                "replication": replication,
                "woman_id": woman_id,
                "strategy": strategy,
                "cost": cost,
                "qaly": qaly,
                "life_years": qaly,
                "cost_undiscounted": cost,
                "qaly_undiscounted": qaly,
                "life_years_undiscounted": qaly,
            }
        )
    return pl.DataFrame(result)


def test_paired_replication_precision_and_average_cohort_totals():
    patients = outcome_frame(
        [
            (0, "x", "a", 100, 2),
            (0, "y", "a", 100, 2),
            (1, "z", "a", 1000, 2),
            (1, "w", "a", 1000, 2),
            (0, "x", "b", 110, 3),
            (0, "y", "b", 110, 3),
            (1, "z", "b", 1030, 3),
            (1, "w", "b", 1030, 3),
        ]
    )
    result = analyze_outcomes(patients, "a", [100])
    incremental = (
        result["incremental_outcomes"]
        .filter(pl.col("strategy") == "b")
        .row(0, named=True)
    )
    assert incremental["incremental_cost"] == 20
    assert incremental["cost_se"] == 10
    assert incremental["icer"] == 20
    assert incremental["incremental_qaly"] == 1
    summary = result["summary"].filter(pl.col("strategy") == "a").row(0, named=True)
    assert summary["computational_sample_size"] == 4
    assert summary["average_cohort_size"] == 2
    assert summary["average_cohort_total_cost"] == 1100
    assert summary["computational_total_cost"] == 2200
    assert result["nmb"].filter(pl.col("strategy") == "b")[0, "incremental_nmb"] == 80


def test_unpaired_strategies_are_rejected():
    patients = outcome_frame([(0, "x", "a", 100, 1), (0, "y", "b", 110, 2)])
    with pytest.raises(ValueError, match="identical women"):
        analyze_outcomes(patients, "a", [100])


@pytest.mark.parametrize(
    "cost,qaly,status",
    [
        (100, 2, "equivalent"),
        (110, 2, "same_effect_more_costly"),
        (90, 2, "same_effect_less_costly"),
        (90, 3, "dominant"),
        (110, 1, "dominated"),
    ],
)
def test_uninformative_icers_have_explicit_null_reasons(cost, qaly, status):
    result = analyze_outcomes(
        outcome_frame([(0, "x", "a", 100, 2), (0, "x", "b", cost, qaly)]), "a", [100]
    )
    row = (
        result["incremental_outcomes"]
        .filter(pl.col("strategy") == "b")
        .row(0, named=True)
    )
    assert row["icer"] is None
    assert row["icer_status"] == status
    assert row["icer_null_reason"]
    assert row["cost_precision_status"] == "unavailable_fewer_than_two_replications"


def test_frontier_strong_extended_and_equivalent_dominance():
    means = pl.DataFrame(
        [
            ("a", 0, 0),
            ("b", 100, 1),
            ("c", 150, 2),
            ("d", 160, 1),
            ("e", 150, 2),
            ("f", 400, 3),
        ],
        orient="row",
        schema=["strategy", "cost", "qaly"],
    )
    frontier = efficiency_frontier(means)
    assert (
        frontier.filter(pl.col("strategy") == "a")[0, "frontier_status"] == "efficient"
    )
    assert (
        frontier.filter(pl.col("strategy") == "b")[0, "frontier_status"]
        == "extendedly_dominated"
    )
    assert (
        frontier.filter(pl.col("strategy") == "d")[0, "frontier_status"]
        == "strongly_dominated"
    )
    assert (
        frontier.filter(pl.col("strategy") == "e")[0, "frontier_status"] == "equivalent"
    )
    assert frontier.filter(pl.col("strategy") == "c")[0, "icer"] == 75
    assert frontier.filter(pl.col("strategy") == "f")[0, "icer"] == 250
    assert (
        frontier.filter(pl.col("strategy") == "a")[0, "icer_status"]
        == "frontier_origin"
    )
    assert (
        frontier.filter(pl.col("strategy") == "c")[0, "icer_status"]
        == "frontier_increment"
    )
    assert frontier.filter(pl.col("strategy") == "c")[0, "icer_null_reason"] is None
    for strategy in ("a", "b", "d", "e"):
        assert frontier.filter(pl.col("strategy") == strategy)[0, "icer"] is None
        assert frontier.filter(pl.col("strategy") == strategy)[0, "icer_null_reason"]


def test_ceac_retains_all_arms_and_splits_ties():
    outcomes = pl.DataFrame(
        [
            (0, "a", 0, 1),
            (0, "b", 0, 1),
            (0, "c", 100, 1),
            (1, "a", 0, 1),
            (1, "b", 10, 1),
            (1, "c", 100, 1),
        ],
        orient="row",
        schema=["draw", "strategy", "cost", "qaly"],
    )
    ceac = calculate_ceac(outcomes, [100])
    assert set(ceac["strategy"]) == {"a", "b", "c"}
    assert ceac.filter(pl.col("strategy") == "a")[0, "probability_best"] == 0.75
    assert ceac.filter(pl.col("strategy") == "b")[0, "probability_best"] == 0.25
    assert ceac.filter(pl.col("strategy") == "c")[0, "probability_best"] == 0
    assert ceac["probability_best"].sum() == 1


def test_highest_expected_nmb_can_differ_from_most_often_best():
    outcomes = pl.DataFrame(
        [
            (0, "a", 10, 1),
            (0, "b", 20, 1),
            (1, "a", 10, 1),
            (1, "b", 20, 1),
            (2, "a", 1000, 1),
            (2, "b", 20, 1),
        ],
        orient="row",
        schema=["draw", "strategy", "cost", "qaly"],
    )
    ceac = calculate_ceac(outcomes, [100])
    assert ceac.filter(pl.col("strategy") == "a")[0, "highest_probability_best"]
    assert not ceac.filter(pl.col("strategy") == "a")[0, "highest_expected_nmb"]
    assert ceac.filter(pl.col("strategy") == "b")[0, "highest_expected_nmb"]


def test_psa_shared_prediction_price_cancels_and_draw_prefix_is_stable():
    patients = outcome_frame([(0, "x", "a", 110, 1), (0, "x", "b", 210, 2)])
    events = pl.DataFrame(
        [
            (0, "x", "a", "prediction", 10),
            (0, "x", "a", "screening", 100),
            (0, "x", "b", "prediction", 10),
            (0, "x", "b", "screening", 200),
        ],
        orient="row",
        schema=[*KEYS, "resource", "cost"],
    )
    result = run_valuation_psa(
        patients, events, "a", [100], 30, 123, 0.0, 0.8, ceac_points=2001
    )
    assert result["psa_summary"]["prediction_price_cancels"].all()
    b_outcomes = result["psa_strategy_outcomes"].filter(pl.col("strategy") == "b")
    np.testing.assert_allclose(b_outcomes["incremental_cost"], 100)
    assert result["psa_draws"]["prediction_multiplier"].std() > 0
    longer = run_valuation_psa(
        patients, events, "a", [100], 40, 123, 0.0, 0.8, ceac_points=2001
    )
    assert_frame_equal(result["psa_draws"], longer["psa_draws"].head(30))
    assert (
        result["psa_strategy_outcomes"].filter(pl.col("strategy") == "a")["qaly"] == 1
    ).all()


def test_dense_ceac_reuses_price_draws_and_resolves_between_summary_thresholds():
    patients = outcome_frame([(0, "x", "a", 100, 1), (0, "x", "b", 150, 1.01)])
    events = pl.DataFrame(
        [(0, "x", "a", "screening", 100), (0, "x", "b", "screening", 150)],
        orient="row",
        schema=[*KEYS, "resource", "cost"],
    )
    args = (patients, events, "a", [0, 25_000], 200, 123, 0.2, 0.4)
    coarse = run_valuation_psa(*args, ceac_points=2)
    dense = run_valuation_psa(*args, ceac_points=251)
    for name in ("psa_draws", "psa_strategy_outcomes", "psa_summary"):
        assert_frame_equal(coarse[name], dense[name])
    assert_frame_equal(
        coarse["ceac"], dense["ceac"].filter(pl.col("wtp").is_in([0.0, 25_000.0]))
    )
    exact = calculate_ceac(dense["psa_strategy_outcomes"], [4_900.0, 5_000.0, 5_100.0])
    assert_frame_equal(
        exact, dense["ceac"].filter(pl.col("wtp").is_in([4_900.0, 5_000.0, 5_100.0]))
    )
    assert 0 < exact.filter(pl.col("strategy") == "b")[1, "probability_best"] < 1
    np.testing.assert_allclose(
        dense["ceac"]
        .group_by("wtp")
        .agg(pl.col("probability_best").sum())["probability_best"],
        1,
    )


def test_ceac_grid_keeps_endpoints_off_grid_summary_values_and_single_threshold():
    assert ceac_wtp_grid([250, 0, 33, 250], 6) == (0, 33, 50, 100, 150, 200, 250)
    assert ceac_wtp_grid([100], 2001) == (100,)


@pytest.mark.parametrize(
    "values,points",
    [([], 2), ([float("inf")], 2), ([-1, 0], 2), ([0, 1], 1), ([0, 1], 2.5)],
)
def test_ceac_grid_rejects_invalid_thresholds_and_resolution(values, points):
    with pytest.raises(ValueError):
        ceac_wtp_grid(values, points)


def test_valuation_rejects_unknown_resource(settings):
    frames = ledgers(events=[{"resource": "unconfigured"}], intervals=[{}])
    with pytest.raises(ValueError, match="No configured unit price"):
        value_ledgers(*frames, settings)


def test_model_prediction_prices_preserve_unpriced_resources_and_health(settings):
    events, intervals, harms = ledgers(
        events=[
            {"resource": "prediction", "strategy": strategy}
            for strategy in ("model_a", "model_b")
        ],
        intervals=[{"strategy": strategy} for strategy in ("model_a", "model_b")],
    )
    original = events.clone()
    prices = {"model_a": 0.0, "model_b": 50.0}
    configured = replace(settings, prediction_costs=prices)
    prices["model_b"] = 999.0
    result = value_ledgers(events, intervals, harms, configured)
    outcomes = result["patient_outcomes"].sort("strategy")
    assert outcomes["cost"].to_list() == [0.0, 50.0]
    assert outcomes["qaly"][0] == outcomes["qaly"][1]
    assert_frame_equal(events, original)
    with pytest.raises(TypeError):
        configured.prediction_costs["model_a"] = 10.0
    with pytest.raises(ValueError, match="finite/nonnegative"):
        replace(settings, prediction_costs={"model_a": -1.0})


def test_columnar_harm_lookup_preserves_exact_unordered_overlap_integrals(settings):
    settings = replace(
        settings,
        utility_ages=(50.0, 50.25, 51.0, 52.0),
        utility_values=(1.0, 0.95, 0.8, 0.7),
        harm_decrements={"screening": 0.8, "diagnostic": 0.3},
    )
    rng = np.random.default_rng(83)
    interval_rows = [
        {
            "woman_id": woman,
            "start": index * 0.33,
            "end": index * 0.33 + float(rng.uniform(0.08, 0.8)),
            "age": 50.0 + index * 0.33,
            "diagnosis_time": diagnosis,
            "diagnosis_stage": "localized",
        }
        for woman, diagnosis in (("a", None), ("b", 0.25), ("c", float("nan")))
        for index in range(8)
    ]
    # Nested, out-of-order, zero-length, pre-entry, and nonoverlapping markers
    # exercise the index without assuming chronological input or disjoint harms.
    marker_rows = [
        {"woman_id": woman, "start": start, "end": end, "kind": kind}
        for woman in ("a", "b", "c")
        for start, end, kind in (
            (0.2, 1.7, "diagnostic"),
            (1.1, 1.5, "screening"),
            (0.0, 0.6, "screening"),
            (0.4, 0.4, "screening"),
            (-0.4, 0.1, "diagnostic"),
            (6.0, 7.0, "inactive_unknown_kind"),
        )
    ]
    events, intervals, harms = ledgers(intervals=interval_rows, harms=marker_rows)
    intervals = intervals.sample(fraction=1, shuffle=True, seed=31)
    harms = harms.sample(fraction=1, shuffle=True, seed=42)
    original = intervals.clone()
    expected = [
        economics._utility_integral(
            row,
            harms.filter(pl.col("woman_id") == row["woman_id"]).to_dicts(),
            settings,
        )
        for row in intervals.iter_rows(named=True)
    ]
    actual = value_ledgers(events, intervals, harms, settings)["valued_intervals"]
    assert actual["qaly_undiscounted"].to_list() == expected
    assert_frame_equal(actual.select(original.columns), original, check_exact=True)


def test_valuation_streams_rows_and_reuses_exact_patterns(settings, monkeypatch):
    events, intervals, harms = ledgers(
        events=[
            {"woman_id": str(woman), "resource": "prediction"} for woman in range(80)
        ],
        intervals=[
            {
                "woman_id": str(woman),
                "start": index / 2,
                "end": (index + 1) / 2,
                "age": 50.0 + index / 2,
            }
            for woman in range(80)
            for index in range(3)
        ],
        harms=[
            {"woman_id": str(woman), "start": start, "end": end, "kind": kind}
            for woman in range(80)
            for start, end, kind in (
                (0.0, 0.2, "screening"),
                (1.1, 1.2, "diagnostic"),
            )
        ],
    )
    integral = economics._utility_integral
    calls = 0

    def counted_integral(*args):
        nonlocal calls
        calls += 1
        return integral(*args)

    def forbid_expansion(*args, **kwargs):
        pytest.fail(
            "Valuation must not expand whole clinical ledgers into dictionaries"
        )

    monkeypatch.setattr(economics, "_utility_integral", counted_integral)
    monkeypatch.setattr(pl.DataFrame, "to_dicts", forbid_expansion)
    actual = value_ledgers(events, intervals, harms, settings)
    assert calls == 3
    assert actual["valued_intervals"]["qaly_undiscounted"].to_list() == pytest.approx(
        [0.46, 0.5, 0.47] * 80
    )
    assert actual["patient_outcomes"]["cost_prediction"].to_list() == [10.0] * 80


@pytest.mark.parametrize("events", [(), ({"resource": "prediction"},)])
def test_valuation_preserves_typed_empty_interval_ledgers(settings, events):
    frames = ledgers(events=events)
    actual = value_ledgers(*frames, settings)
    assert actual["valued_intervals"].is_empty()
    assert actual["valued_intervals"]["qaly"].dtype == pl.Float64
    assert actual["valued_intervals"]["resource"].dtype == pl.String
    assert len(actual["patient_outcomes"]) == len(events)
