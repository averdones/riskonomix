"""Table contracts independent of simulation and of a particular Parquet engine."""

import json
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from polars.testing import assert_frame_equal

from riskonomix.clinical import Episode, History, Tumor
from riskonomix.economics import analyze_outcomes, calculate_ceac, run_valuation_psa
from riskonomix.persistence import (
    BUNDLE_SCHEMA_VERSION,
    refresh_manifest,
    save_table,
    verify_bundle,
)
from riskonomix.tables import TABLE_SCHEMAS, records_frame


@pytest.mark.parametrize("shuffle", [False, True])
def test_economic_reference_preserves_pairing_and_unequal_cohort_weights(shuffle):
    reference = json.loads(
        (Path(__file__).parent / "data/economics_reference.json").read_text()
    )
    patients = pl.from_dicts(reference["patients"])
    events = pl.from_dicts(reference["events"])
    if shuffle:
        patients = patients.sample(fraction=1, shuffle=True, seed=12)
        events = events.sample(fraction=1, shuffle=True, seed=43)
    wtp = [0.0, 100.0, 1000.0]
    actual = analyze_outcomes(patients, "a", wtp)
    actual.update(
        run_valuation_psa(patients, events, "a", wtp, 12, 123, 0.3, 0.8, ceac_points=2)
    )
    for name, rows in reference["expected"].items():
        table = actual[name]
        expected = pl.from_dicts(rows, schema=table.schema)
        assert_frame_equal(table, expected, rel_tol=1e-12, abs_tol=1e-10)


@pytest.mark.parametrize("name", TABLE_SCHEMAS)
def test_empty_scientific_tables_have_portable_typed_schemas(name, tmp_path):
    frame = records_frame(name, [])
    assert frame.schema == TABLE_SCHEMAS[name]
    assert pl.Null not in frame.dtypes
    (tmp_path / "tables").mkdir()
    save_table(tmp_path, name, frame)
    path = tmp_path / "tables" / f"{name}.parquet"
    assert_frame_equal(pl.read_parquet(path), frame.select(sorted(frame.columns)))
    assert pl.read_parquet_schema(path) == frame.select(sorted(frame.columns)).schema
    refresh_manifest(tmp_path)
    verify_bundle(tmp_path)
    manifest = json.loads((tmp_path / "metadata/manifest.json").read_text())
    assert manifest["schema_version"] == BUNDLE_SCHEMA_VERSION


def test_nested_histories_round_trip_with_empty_and_null_episodes(tmp_path):
    episode = Episode(
        episode_id=0,
        onset_age=51.0,
        growth=0.1,
        lmp=True,
        initial_nodes=0,
        distant_age=None,
        regression_age=51.5,
        subtype_draw=0.2,
        survival_draw=0.3,
        cure_draw=0.4,
        trajectory=(
            Tumor(51.0, 0.1, 0, "in_situ", False),
            Tumor(51.5, 1.0, 0, "in_situ", True),
        ),
    )
    histories = [
        History(
            str(i),
            "evaluation",
            0,
            i,
            50.0,
            100.0,
            None,
            None,
            True,
            episodes,
            (0.1, 0.2),
            (0.3, 0.4),
            (0.5, 0.6),
            (0.7, 0.8),
        )
        for i, episodes in enumerate([(), (episode,)])
    ]
    frame = records_frame("histories", [h.to_dict() for h in histories])
    path = tmp_path / "histories.parquet"
    frame.write_parquet(path)
    restored = pl.read_parquet(path)
    assert_frame_equal(frame, restored, check_exact=True)
    assert [
        History.from_dict(row) for row in restored.iter_rows(named=True)
    ] == histories


def test_late_clinical_fields_and_nullable_integer_ids_are_retained():
    rows = [{"event": "screen", "time": i / 2, "episode_id": None} for i in range(150)]
    rows.append(
        {"event": "diagnosis", "time": 75.0, "episode_id": 2, "nodes": 3, "er": True}
    )
    frame = records_frame("clinical_events", rows)
    assert frame[150, "nodes"] == 3
    assert frame[150, "er"] is True
    assert frame["episode_id"].dtype == pl.Int64
    assert frame["episode_id"].null_count() == 150
    with pytest.raises(ValueError, match="Unexpected clinical_events fields"):
        records_frame("clinical_events", [{"unrecognized": 1}])


@pytest.mark.parametrize("value", [None, float("nan"), float("inf")])
def test_ceac_rejects_missing_or_nonfinite_outcomes(value):
    frame = pl.DataFrame(
        {"draw": [0], "strategy": ["a"], "cost": [value], "qaly": [1.0]}
    )
    with pytest.raises(ValueError, match="finite"):
        calculate_ceac(frame, [100.0])


def test_ceac_pairs_shuffled_draws_and_rejects_duplicate_or_missing_arms():
    frame = pl.DataFrame(
        {
            "draw": [0, 0, 1, 1],
            "strategy": ["a", "b", "a", "b"],
            "cost": [1.0, 1.0, 1.0, 2.0],
            "qaly": [1.0] * 4,
        }
    )
    assert_frame_equal(
        calculate_ceac(frame, [100.0]), calculate_ceac(frame.reverse(), [100.0])
    )
    with pytest.raises(ValueError, match="one row"):
        calculate_ceac(pl.concat([frame, frame.head(1)]), [100.0])
    with pytest.raises(ValueError, match="every selected strategy"):
        calculate_ceac(frame.head(3), [100.0])
    np.testing.assert_array_equal(
        calculate_ceac(frame, [100.0])["probability_best"], [0.75, 0.25]
    )


def test_price_psa_is_exact_under_repeated_shuffled_event_reductions():
    reference = json.loads(
        (Path(__file__).parent / "data/economics_reference.json").read_text()
    )
    patients = pl.from_dicts(reference["patients"])
    rng = np.random.default_rng(771)
    rows = []
    for patient in patients.iter_rows(named=True):
        for resource in ("screening", "prediction"):
            for amount in rng.lognormal(2, 3, 1000):
                rows.append(
                    {
                        **{
                            key: patient[key]
                            for key in ("replication", "woman_id", "strategy")
                        },
                        "resource": resource,
                        "cost": float(amount),
                    }
                )
    events = pl.from_dicts(rows)
    expected = run_valuation_psa(
        patients, events, "a", [0.0, 1000.0], 3, 123, 0.3, 0.8, ceac_points=2
    )
    for seed in range(5):
        shuffled = events.sample(fraction=1, shuffle=True, seed=seed)
        actual = run_valuation_psa(
            patients, shuffled, "a", [0.0, 1000.0], 3, 123, 0.3, 0.8, ceac_points=2
        )
        for name in expected:
            assert_frame_equal(actual[name], expected[name], check_exact=True)
