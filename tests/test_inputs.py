"""Processed input validation and scientific lookup contracts."""

import csv
import json
import math
import shutil
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from riskonomix.clinical import annual_to_cycle, onset_probability
from riskonomix.config import load_settings
from riskonomix.inputs import (
    data_directory,
    load_inputs,
    sha256,
    survival,
    survival_quantile,
)
from riskonomix.treatment import validate_coverage

CONFIG = Path(__file__).resolve().parents[1] / "config/verification/sanity_check.toml"


def test_apc_forward_lag_rate_conversion_interpolation_and_clamping():
    data = load_inputs()
    settings = load_settings(CONFIG)[0]
    assert data.incidence(50, 2000) == 216
    assert data.incidence(50, 2100) == data.incidence(50, 2010) == 209
    assert data.incidence(100, 2200) == data.incidence(84, 2010)
    assert data.incidence(0, 1800) == data.incidence(20, 1975)
    expected = sum(data.incidence(a, y) for a in (50, 51) for y in (2000, 2001)) / 4
    assert data.incidence(50.5, 2000.5) == pytest.approx(expected)
    rate = 216 / 100000 * 0.90 / (1 - 0.42) * 0.72
    assert onset_probability(47, 1997, settings, data, "B") == pytest.approx(
        1 - math.exp(-rate * 0.5)
    )
    with pytest.raises(FrozenInstanceError):
        data.apc_ages = (0,)  # ty: ignore[invalid-assignment]


def test_mortality_is_annual_probability_by_cohort_and_attained_integer_age():
    data = load_inputs()
    assert (
        data.other_probability(50, 1970)
        == data.other_probability(50.5, 1970)
        == 0.00224
    )
    assert data.other_probability(50, 1960) == 0.00242
    assert annual_to_cycle(data.other_probability(50.5, 1970)) == pytest.approx(
        1 - math.sqrt(1 - 0.00224)
    )
    settings = load_settings(CONFIG, {"population.entry_year": 2100})[0]
    with pytest.raises(ValueError, match="does not cover"):
        validate_coverage(settings, data)


def test_detection_knots_calendar_and_age_transition():
    data = load_inputs()
    assert data.screen_probability(0.2, 49, 2000) == 0
    assert (
        data.screen_probability(0.2001, 49, 2000)
        == data.screen_probability(0.5, 49, 2000)
        == 0.2
    )
    assert data.screen_probability(0.5, 50, 2000) == 0.3
    assert data.screen_probability(0.75, 49, 1984) == 0.35
    assert data.screen_probability(0.75, 49, 1992) == pytest.approx((0.35 + 0.60) / 2)
    assert (
        data.screen_probability(1.5, 50, 2500)
        == data.screen_probability(1.5, 50, 2000)
        == 0.8
    )
    assert data.screen_probability(0.5, 50, 1900) == 0.1
    assert data.symptom_probability(2, 1990) == 0.15
    assert data.symptom_probability(2, 2000) == 0.3
    assert data.symptom_probability(2, 1995) == pytest.approx(0.225)
    assert annual_to_cycle(data.symptom_probability(2, 1990)) == pytest.approx(
        1 - math.sqrt(0.85)
    )


@pytest.mark.parametrize(
    "age,gap,expected",
    [
        (29, None, 0.87),
        (40, None, 0.85),
        (49, 1, 0.91),
        (50, 2, 0.92),
        (65, 3, 0.92),
        (65, 4, 0.92),
        (65, 4.5, 0.89),
    ],
)
def test_specificity_uses_age_and_attended_screen_gap(age, gap, expected):
    assert load_inputs().screen_specificity(age, gap) == expected


def test_survival_log_interpolation_inverse_tail_and_age_groups():
    curve = (0.8, 0.5, *([0.5] * 18))
    assert survival(curve, 0) == 1
    assert survival(curve, 0.5) == pytest.approx(math.sqrt(0.8))
    assert survival(curve, 1.5) == pytest.approx(math.sqrt(0.8 * 0.5))
    assert survival(curve, 25) == 0.5
    assert survival_quantile(curve, 0.25) == pytest.approx(
        1 + math.log(0.8 / 0.75) / math.log(0.8 / 0.5)
    )
    assert math.isinf(survival_quantile(curve, 0.8))
    exponential = tuple(0.9**t for t in range(1, 21))
    assert survival(exponential, 30) == pytest.approx(0.9**30)
    assert survival(exponential, survival_quantile(exponential, 0.99)) == pytest.approx(
        0.01
    )
    data = load_inputs()
    assert data.curve("ER+HER2-", "localized", 20, 1) == data.curve(
        "ER+HER2-", "localized", 25, 1
    )
    assert data.curve("ER+HER2-", "localized", 99, 1) == data.curve(
        "ER+HER2-", "localized", 70, 1
    )
    assert data.curve("ER+HER2-", "distant", 49, 1) != data.curve(
        "ER+HER2-", "distant", 50, 1
    )


def test_corrupt_inputs_rejected_before_preparation(tmp_path):
    shutil.copytree(data_directory("processed"), tmp_path / "inputs")
    target = tmp_path / "inputs/apc.csv"
    target.write_bytes(target.read_bytes() + b"invalid")
    with pytest.raises(ValueError, match="checksum mismatch"):
        load_inputs(str(target.parent))


def test_table_keys_are_validated_and_row_order_does_not_change_lookup(tmp_path):
    root = tmp_path / "tables"
    shutil.copytree(data_directory("processed"), root)
    path = root / "screening.csv"
    header, *rows = path.read_text().splitlines()
    path.write_text("\n".join([header, *reversed(rows)]) + "\n")
    manifest_path = root / "input_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["tables"]["screening.csv"]["sha256"] = sha256(path.read_bytes())
    manifest_path.write_text(json.dumps(manifest))
    assert load_inputs(str(root)) == load_inputs()
    rows[-1] = rows[0]
    path.write_text("\n".join([header, *rows]) + "\n")
    manifest["tables"]["screening.csv"]["sha256"] = sha256(path.read_bytes())
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="Duplicate, missing or unexpected keys"):
        load_inputs(str(root))


def test_packaged_table_manifests_match_csv_bytes_and_row_counts():
    root = data_directory("processed")
    for folder, filename in (
        (root, "input_manifest.json"),
        (root / "reference", "manifest.json"),
    ):
        tables = json.loads((folder / filename).read_text())["tables"]
        assert set(tables) == {p.name for p in folder.glob("*.csv")}
        for name, descriptor in tables.items():
            path = folder / name
            assert sha256(path.read_bytes()) == descriptor["sha256"]
            with path.open(newline="") as stream:
                assert len(list(csv.DictReader(stream))) == descriptor["rows"]
