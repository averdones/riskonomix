"""Versioned CISNET input conversion and immutable, offline runtime tables."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module
from importlib.resources import files
from pathlib import Path
from typing import Any

import numpy as np

from riskonomix.density import DENSITIES, DENSITY_AGES, derive_transitions

SUBTYPES = ("ER+HER2+", "ER+HER2-", "ER-HER2+", "ER-HER2-")
SURVIVAL_STAGES = ("localized", "regional", "distant")
AGE_GROUPS = ("25-39", "40-49", "50-59", "60-69", "70+")
SIZE_GROUPS = ("<2", "2-5", ">5")
TABLES = (
    "apc",
    "mortality",
    "screening",
    "symptoms",
    "specificity",
    "subtypes",
    "survival_er",
    "survival_erher2",
    "mammography_performance",
    "baseline_utilities",
    "density_prevalence",
    "density_relative_risk",
    "density_transitions",
    "density_mammography",
)
REFERENCE_TABLES = (
    "dm_dbt_sensitivity_bcsc_advance_2023_table_c2",
    "dm_dbt_performance_cisnet_2024_table_3",
    "historical_cure_probabilities_modelw_2013_table_5",
    "density_mammography_trentham_dietz_2016_appendix_3",
    "density_miglioretti_2016_appendix_2",
    "density_transitions_miglioretti_2016_appendix_2",
    "density_mammography_cisnet_2015_table_2",
    "density_prevalence_cisnet_2015_table_4",
)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def data_directory(kind: str, directory: str = "packaged") -> Path:
    return (
        Path(str(files("riskonomix").joinpath(f"data/{kind}/cisnet")))
        if directory == "packaged"
        else Path(directory).resolve()
    )


def _csv(data: bytes) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)):
        raise ValueError("Missing or duplicate CSV headers")
    return list(reader)


def _encode(rows: list[dict[str, Any]]) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def input_snapshot(directory: str = "packaged") -> tuple[tuple[str, bytes], ...]:
    root = data_directory("processed", directory)
    names = [*(f"{name}.csv" for name in TABLES), "input_manifest.json"]
    return tuple((name, (root / name).read_bytes()) for name in names)


def input_hashes(directory: str = "packaged") -> dict[str, str]:
    return {name: sha256(data) for name, data in input_snapshot(directory)}


def convert_inputs(
    source: Path | None = None, destination: Path | None = None, *, check: bool = False
) -> dict[str, Any]:
    """Maintainer operation. Validate everything before replacing derived files."""
    # Optional `inputs` extra; never imported by simulation or reporting.
    xlrd = import_module("xlrd")

    if source is None:
        raise ValueError(
            "Input conversion requires an explicit source archive directory"
        )
    destination = destination or data_directory("processed")
    if source.resolve() == destination.resolve():
        raise ValueError("Raw and processed directories must differ")
    sources = json.loads((source / "sources.json").read_text())
    for name, description in sources.items():
        if sha256((source / name).read_bytes()) != description["sha256"]:
            raise ValueError(f"Raw source checksum mismatch: {name}")
    output: dict[str, bytes] = {}
    density_rows = _csv((source / "density_cisnet_2018_table_2.csv").read_bytes())
    if [(r["age_lower"], r["density"]) for r in density_rows] != [
        (str(a), d) for a in DENSITY_AGES for d in DENSITIES
    ]:
        raise ValueError("Invalid 2018 density source keys/order")
    prevalence = tuple(
        tuple(
            float(r["prevalence"])
            / sum(
                float(x["prevalence"])
                for x in density_rows
                if x["age_lower"] == str(age)
            )
            for r in density_rows
            if r["age_lower"] == str(age)
        )
        for age in DENSITY_AGES
    )
    transitions = derive_transitions(prevalence)
    output["density_prevalence.csv"] = _encode(
        [
            dict(age_lower=age, density=density, probability=prevalence[a][d])
            for a, age in enumerate(DENSITY_AGES)
            for d, density in enumerate(DENSITIES)
        ]
    )
    output["density_relative_risk.csv"] = _encode(
        [
            {k: r[k] for k in ("age_lower", "density", "relative_risk")}
            for r in density_rows
        ]
    )
    output["density_transitions.csv"] = _encode(
        [
            dict(
                age=age,
                from_density=before,
                to_density=after,
                probability=transitions[a][i][j],
            )
            for a, age in enumerate(DENSITY_AGES[1:])
            for i, before in enumerate(DENSITIES)
            for j, after in enumerate(DENSITIES)
        ]
    )
    output["density_mammography.csv"] = _encode(
        [
            {
                k: r[k]
                for k in (
                    "age_lower",
                    "density",
                    "interval",
                    "sensitivity_invasive",
                    "sensitivity_in_situ",
                    "specificity",
                )
            }
            for r in _csv(
                (
                    source / "density_mammography_trentham_dietz_2016_appendix_3.csv"
                ).read_bytes()
            )
        ]
    )
    output["apc.csv"] = _encode(
        [
            {
                "age": int(r["age"]),
                "year": int(r["year"]),
                "annual_rate_per_100000": float(r["noscreen"]),
            }
            for r in _csv((source / "data-di-comb.csv").read_bytes())
        ]
    )
    output["mortality.csv"] = _encode(
        [
            {
                "age": int(r["age"]),
                "cohort": int(r["cohort"]),
                "annual_probability_per_100000": float(r["y"]),
            }
            for r in _csv((source / "bcmort-other_cause.csv").read_bytes())
        ]
    )
    for name in ("screening", "symptoms", "specificity"):
        output[f"{name}.csv"] = (source / f"{name}.csv").read_bytes()
    for name, raw in (
        ("mammography_performance", "mammography_performance_cisnet_2018_table_3"),
        ("baseline_utilities", "baseline_utilities_cisnet_2024_table_a4"),
    ):
        output[f"{name}.csv"] = (source / f"{raw}.csv").read_bytes()
    raw_subtypes = _csv((source / "subtypes.csv").read_bytes())
    converted = []
    for row in raw_subtypes:
        group = [r for r in raw_subtypes if r["ajcc_group"] == row["ajcc_group"]]
        converted.append(
            {
                "ajcc_group": row["ajcc_group"],
                "subtype": row["subtype"],
                **{
                    f"{mode}_probability": float(row[f"{mode}_percent"])
                    / sum(float(r[f"{mode}_percent"]) for r in group)
                    for mode in ("screen_interval", "clinical")
                },
            }
        )
    output["subtypes.csv"] = _encode(converted)
    workbook = xlrd.open_workbook(source / "appendix_spreadsheet_online_supp.xls")
    if workbook.sheet_names() != ["ER", "ERHER2"]:
        raise ValueError("Expected ER and ERHER2 source sheets")
    for name, count in (("ER", 90), ("ERHER2", 180)):
        sheet = workbook.sheet_by_name(name)
        if sheet.nrows != count + 2 or sheet.ncols != 24:
            raise ValueError(f"Unexpected shape in {name}")
        if sheet.row_values(1)[4:] != list(range(1, 21)):
            raise ValueError(f"Unexpected two-row survival header in {name}")
        rows = []
        for i in range(2, sheet.nrows):
            values = sheet.row_values(i)
            rows.append(
                {
                    "subtype": str(values[0]).replace(",", "").replace(" ", ""),
                    "stage": {
                        "Local": "localized",
                        "Regional": "regional",
                        "Distant": "distant",
                    }[str(values[1])],
                    "age_group": values[2],
                    "size_group": str(values[3]).replace(" ", ""),
                    **{f"survival_year_{j}": values[j + 3] for j in range(1, 21)},
                }
            )
        output[f"survival_{name.lower()}.csv"] = _encode(rows)
    sources = {name: dict(record) for name, record in sources.items()}
    sources["mammography_performance_cisnet_2018_table_3.csv"]["description"] = (
        "All-density BCSC probabilities; source DCIS maps to the in-situ model stage."
    )
    manifest = {
        "schema_version": 3,
        "dataset": "cisnet_selected_v3",
        "sources": {k: v for k, v in sources.items() if v.get("use") != "reference"},
        "tables": {
            name: {"sha256": sha256(data), "rows": len(_csv(data))}
            for name, data in output.items()
        },
        "transformations": [
            "APC noscreen is a rate per 100000 woman-years; no extrapolation stored in raw data.",
            "Mortality y is an annual probability per 100000, not a hazard rate.",
            "Survival headers flattened from two rows; full stored precision preserved.",
            "Subtype percentages normalized by their published row totals.",
            "Historical film/symptom curves retained; 2018 all-density digital targets require independent fitting.",
            "2024 general-health utilities are constant age bands; runtime overrides are recorded in configuration.",
            "2018 Table 2 density prevalence normalized within age (40-49 published sum 0.99); relative risks unchanged, population-average referent.",
            "Density transitions derived uniquely from normalized marginals: drop(k)=(sum(next[:k])-sum(previous[:k]))/previous[k]; remaining mass stays. This is Riskonomix reconstruction, not a published transition release.",
            "2016 density mammography Appendix Table 3 provides 50+ sensitivity targets and specificity; its prevalence and biopsy columns are reference only. Source DCIS maps to Riskonomix in situ.",
        ],
    }
    output["input_manifest.json"] = (
        json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    ).encode()
    _load(tuple(sorted(output.items())))
    references = {}
    for name in REFERENCE_TABLES:
        data = (source / f"{name}.csv").read_bytes()
        rows = _csv(data)
        validate_reference(name, rows)
        references[f"{name}.csv"] = {
            "sha256": sha256(data),
            "rows": len(rows),
            "source": sources[f"{name}.csv"],
        }
        output[f"reference/{name}.csv"] = data
    output["reference/manifest.json"] = (
        json.dumps(
            {
                "schema_version": 1,
                "use": "reference_only_not_loaded_by_studies",
                "tables": references,
                "sources": {
                    k: v for k, v in sources.items() if v.get("use") == "reference"
                },
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode()
    changed = [
        name
        for name, data in output.items()
        if not (destination / name).is_file()
        or (destination / name).read_bytes() != data
    ]
    if check and changed:
        raise ValueError(f"Processed inputs are missing or stale: {', '.join(changed)}")
    if not check:
        destination.mkdir(parents=True, exist_ok=True)
        for name in changed:
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(f".{target.name}.tmp")
            temporary.write_bytes(output[name])
            temporary.replace(target)
    return {"checked": len(output), "changed": changed, "check_only": check}


def validate_reference(name: str, rows: list[dict[str, str]]) -> None:
    """Reference archives preserve published units and missing combinations."""
    if name.startswith("density_"):
        if not rows:
            raise ValueError("Empty density reference")
        keys = [
            tuple(
                r[k]
                for k in r
                if k
                in (
                    "age_lower",
                    "age",
                    "density",
                    "from_density",
                    "to_density",
                    "interval",
                )
            )
            for r in rows
        ]
        if len(keys) != len(set(keys)):
            raise ValueError("Duplicate density reference keys")
        expected_rows = {
            "density_mammography_trentham_dietz_2016_appendix_3": 32,
            "density_miglioretti_2016_appendix_2": 12,
            "density_transitions_miglioretti_2016_appendix_2": 32,
            "density_mammography_cisnet_2015_table_2": 45,
            "density_prevalence_cisnet_2015_table_4": 32,
        }
        if len(rows) != expected_rows[name]:
            raise ValueError("Incomplete density reference table")
        for row in rows:
            for key, value in row.items():
                if key in ("density", "from_density", "to_density"):
                    if value not in (*DENSITIES, "all"):
                        raise ValueError("Invalid density reference category")
                elif key not in ("age", "age_lower", "interval"):
                    upper = (
                        100
                        if key.endswith("percent")
                        else math.inf
                        if key == "relative_risk"
                        else 1
                    )
                    if (
                        not math.isfinite(float(value))
                        or not 0 <= float(value) <= upper
                    ):
                        raise ValueError("Invalid density reference value")
        return
    if name.startswith("dm_dbt"):
        expected = {
            (a, i, d)
            for a in ("40-44", "45-49", "50-64", "65-74")
            for i in ("first", "annual", "biennial")
            for d in "abcd"
            if not (a == "65-74" and i == "first")
        }
        keys = [(r["age_group"], r["interval"], r["density"]) for r in rows]
        if len(keys) != len(expected) or set(keys) != expected:
            raise ValueError(
                "Missing, duplicate or invented DBT reference combinations"
            )
        for row in rows:
            if row["modality_scope"] != "dm_and_dbt_shared":
                raise ValueError("Source sensitivity is shared by DM and DBT")
            for key, value in row.items():
                if key == "sensitivity" or key.endswith("_percent"):
                    upper = 100 if key.endswith("_percent") else 1
                    if (
                        not math.isfinite(float(value))
                        or not 0 <= float(value) <= upper
                    ):
                        raise ValueError("Invalid reference probability/percentage")
    else:
        keys = {(r["stage"], r["age_group"], r["er"]) for r in rows}
        expected = {
            (s, a, e)
            for s in ("in_situ", "localized", "regional", "distant")
            for a in ("under50", "50-59", "60-69", "70+")
            for e in ("positive", "negative")
        }
        if len(rows) != 32 or keys != expected:
            raise ValueError("Incomplete historical cure reference")
        for row in rows:
            for key, value in row.items():
                if (
                    key not in ("stage", "age_group", "er")
                    and not 0 <= float(value) <= 1
                ):
                    raise ValueError("Invalid historical cure probability")


def age_group(age: float) -> int:
    return bisect_right((40, 50, 60, 70), age)


def size_group(size: float) -> int:
    return 0 if size < 2 else 1 if size <= 5 else 2


def ajcc_group(size: float, nodes: int, stage: str) -> str:
    if stage == "in_situ":
        return "I"
    if nodes >= 4 or (nodes > 0 and size > 5):
        return "III/IV"
    if nodes == 0:
        return "I" if size <= 2 else "IIA" if size <= 5 else "IIB"
    return "IIA" if size <= 2 else "IIB"


def survival(curve: tuple[float, ...], time: float) -> float:
    if time <= 0:
        return 1.0
    if time >= 20:
        if curve[-1] == 0:
            return 0.0
        hazard = math.log(curve[-2] / curve[-1])
        return curve[-1] * math.exp(-hazard * (time - 20))
    index = int(time)
    lo, hi = (1.0 if index == 0 else curve[index - 1]), curve[index]
    if lo == 0:
        return 0.0
    if hi == 0:
        return lo if time == index else 0.0
    return lo * (hi / lo) ** (time - index)


def survival_quantile(curve: tuple[float, ...], draw: float) -> float:
    """Inverse CDF; an exactly flat tail retains its probability mass at infinity."""
    if not 0 <= draw < 1:
        raise ValueError("Survival draw must lie in [0, 1)")
    target, previous = 1 - draw, 1.0
    for year, value in enumerate(curve, 1):
        if value <= target and value < previous:
            if value == 0:
                return float(year)
            return year - 1 + math.log(previous / target) / math.log(previous / value)
        previous = value
    if curve[-1] == curve[-2]:
        return math.inf
    return 20 + math.log(curve[-1] / target) / math.log(curve[-2] / curve[-1])


@dataclass(frozen=True)
class InputData:
    apc_ages: tuple[int, ...]
    apc_years: tuple[int, ...]
    apc_rates: tuple[tuple[float, ...], ...]
    mortality_cohorts: tuple[int, ...]
    mortality: tuple[tuple[float, ...], ...]
    screening: tuple[tuple[float, ...], ...]
    symptoms: tuple[tuple[float, ...], ...]
    specificity: tuple[tuple[float, ...], ...]
    subtypes: tuple[tuple[float, ...], ...]
    curves: tuple[tuple[float, ...], ...]
    performance: tuple[tuple[float, ...], ...]
    baseline_utilities: tuple[tuple[float, float], ...]
    density_prevalence: tuple[tuple[float, ...], ...]
    density_relative_risks: tuple[tuple[float, ...], ...]
    density_transitions: tuple[tuple[tuple[float, ...], ...], ...]
    density_performance: tuple[tuple[float, ...], ...]

    def density_risk(self, age: float, density: str | None) -> float:
        if age < 40:
            return 1.0
        if density not in DENSITIES:
            raise ValueError("An onset exposure at age 40+ requires a density category")
        return self.density_relative_risks[bisect_right((50, 65), age)][
            DENSITIES.index(density)
        ]

    def incidence(self, age: float, year: float) -> float:
        y = min(max(year, self.apc_years[0]), self.apc_years[-1])
        index = min(int(y) - self.apc_years[0], len(self.apc_years) - 2)
        weight = y - self.apc_years[index]
        return float(
            (1 - weight) * np.interp(age, self.apc_ages, self.apc_rates[index])
            + weight * np.interp(age, self.apc_ages, self.apc_rates[index + 1])
        )

    def other_probability(self, age: float, cohort: int) -> float:
        if cohort not in self.mortality_cohorts or not 0 <= age < len(
            self.mortality[0]
        ):
            raise ValueError(
                f"Mortality table does not cover age={age}, cohort={cohort}"
            )
        return self.mortality[cohort - self.mortality_cohorts[0]][int(age)] / 100000

    def screen_probability(self, size: float, age: float, year: float) -> float:
        if size <= 0.2:
            return 0.0
        knots = (0.5, 0.75, 1.5, 2.0, 5.0, 8.0)
        index = 0 if age < 50 else 2
        weight = min(1.0, max(0.0, (year - 1984) / 16))
        return float(
            (1 - weight) * np.interp(size, knots, self.screening[index])
            + weight * np.interp(size, knots, self.screening[index + 1])
        )

    def symptom_probability(self, size: float, year: float) -> float:
        knots = (0.3, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 8.0)
        weight = min(1.0, max(0.0, (year - 1990) / 10))
        return float(
            (1 - weight) * np.interp(size, knots, self.symptoms[0])
            + weight * np.interp(size, knots, self.symptoms[1])
        )

    def screen_specificity(
        self,
        age: float,
        gap: float | None,
        first_gap: float = 4.0,
        *,
        digital: bool = False,
        density: str | None = None,
    ) -> float:
        band = bisect_right((40, 50, 65), age)
        interval = (
            0
            if gap is None or gap > first_gap
            else 1
            if gap <= 1.5
            else 2
            if gap <= 2.5
            else 3
        )
        if density is not None:
            if not digital or age < 50 or density not in DENSITIES:
                raise ValueError("Unsupported density-specific mammography lookup")
            return self.density_performance[
                (int(age >= 65) * 4 + DENSITIES.index(density)) * 4 + interval
            ][2]
        return (
            self.performance[16 + band * 4 + interval][2]
            if digital
            else self.specificity[band][interval]
        )

    def subtype_probabilities(
        self, size: float, nodes: int, stage: str, screened: bool
    ) -> tuple[float, ...]:
        group = ("I", "IIA", "IIB", "III/IV").index(ajcc_group(size, nodes, stage))
        return self.subtypes[group * 2 + (0 if screened else 1)]

    def curve(
        self, subtype: str, stage: str, age: float, size: float
    ) -> tuple[float, ...]:
        index = (
            SUBTYPES.index(subtype) * 45
            + SURVIVAL_STAGES.index(stage) * 15
            + age_group(age) * 3
            + size_group(size)
        )
        return self.curves[index]


def load_inputs(directory: str = "packaged") -> InputData:
    return _load(input_snapshot(directory))


@lru_cache(maxsize=4)
def _load(snapshot: tuple[tuple[str, bytes], ...]) -> InputData:
    payload = dict(snapshot)
    manifest = json.loads(payload["input_manifest.json"])
    if manifest["schema_version"] != 3 or manifest["dataset"] != "cisnet_selected_v3":
        raise ValueError("Unsupported input schema or dataset")
    if set(manifest["tables"]) != {f"{name}.csv" for name in TABLES}:
        raise ValueError("Unexpected input table inventory")
    tables = {}
    for name in TABLES:
        content = payload[f"{name}.csv"]
        descriptor = manifest["tables"][f"{name}.csv"]
        if sha256(content) != descriptor["sha256"]:
            raise ValueError(f"Input checksum mismatch: {name}")
        tables[name] = _csv(content)
        if len(tables[name]) != descriptor["rows"]:
            raise ValueError(f"Input row count mismatch: {name}")

    headers = {
        "density_prevalence": ("age_lower", "density", "probability"),
        "density_relative_risk": ("age_lower", "density", "relative_risk"),
        "density_transitions": ("age", "from_density", "to_density", "probability"),
        "density_mammography": (
            "age_lower",
            "density",
            "interval",
            "sensitivity_invasive",
            "sensitivity_in_situ",
            "specificity",
        ),
        "apc": ("age", "year", "annual_rate_per_100000"),
        "mortality": ("age", "cohort", "annual_probability_per_100000"),
        "screening": ("age_group", "year", "diameter_cm", "probability"),
        "symptoms": ("year", "diameter_cm", "annual_probability"),
        "specificity": ("age_lower", "interval", "specificity"),
        "mammography_performance": (
            "modality",
            "age_lower",
            "interval",
            "sensitivity_invasive",
            "sensitivity_in_situ",
            "specificity",
        ),
        "baseline_utilities": ("age_lower", "utility"),
        "subtypes": (
            "ajcc_group",
            "subtype",
            "screen_interval_probability",
            "clinical_probability",
        ),
        **{
            name: (
                "subtype",
                "stage",
                "age_group",
                "size_group",
                *(f"survival_year_{j}" for j in range(1, 21)),
            )
            for name in ("survival_er", "survival_erher2")
        },
    }
    for name, columns in headers.items():
        if not tables[name] or any(set(r) != set(columns) for r in tables[name]):
            raise ValueError(f"Unexpected columns in {name}")

    def number(value: str, upper: float = math.inf) -> float:
        parsed = float(value)
        if not math.isfinite(parsed) or not 0 <= parsed <= upper:
            raise ValueError("Input value outside its finite nonnegative domain")
        return parsed

    def grid(name: str, x: str, y: str, value: str, upper: float = math.inf):
        rows = tables[name]
        xs = tuple(sorted({int(r[x]) for r in rows}))
        ys = tuple(sorted({int(r[y]) for r in rows}))
        values = {(int(r[x]), int(r[y])): number(r[value], upper) for r in rows}
        if len(values) != len(rows) or len(values) != len(xs) * len(ys):
            raise ValueError(f"Duplicate or missing grid cells in {name}")
        if xs != tuple(range(xs[0], xs[-1] + 1)) or ys != tuple(
            range(ys[0], ys[-1] + 1)
        ):
            raise ValueError(f"Non-contiguous grid in {name}")
        return xs, ys, tuple(tuple(values[a, b] for a in xs) for b in ys)

    ages, years, apc = grid("apc", "age", "year", "annual_rate_per_100000")
    if ages != tuple(range(20, 85)) or years != tuple(range(1975, 2011)):
        raise ValueError("Selected APC dataset requires ages 20-84 and years 1975-2010")
    mortality_ages, cohorts, mortality = grid(
        "mortality", "age", "cohort", "annual_probability_per_100000", 100000
    )
    if mortality_ages[0] != 0:
        raise ValueError("Mortality ages must start at zero")

    def keyed(name: str, columns: tuple[str, ...], expected: Sequence[tuple[str, ...]]):
        mapping = {tuple(row[k] for k in columns): row for row in tables[name]}
        if len(mapping) != len(tables[name]) or set(mapping) != set(expected):
            raise ValueError(f"Duplicate, missing or unexpected keys in {name}")
        return mapping

    screen_knots = ("<=0.2", "0.2-0.5", "0.75", "1.5", "2", "5", "8")
    mapping = keyed(
        "screening",
        ("age_group", "year", "diameter_cm"),
        [
            (a, y, k)
            for a in ("under50", "50plus")
            for y in ("1984", "2000")
            for k in screen_knots
        ],
    )
    screening_full = tuple(
        tuple(number(mapping[a, y, k]["probability"], 1) for k in screen_knots)
        for a in ("under50", "50plus")
        for y in ("1984", "2000")
    )
    if any(
        row[0] != 0 or any(b < a for a, b in zip(row, row[1:], strict=False))
        for row in screening_full
    ):
        raise ValueError("Screening curves must start at zero and be non-decreasing")
    screening = tuple(row[1:] for row in screening_full)
    symptom_knots = ("0.3", "1", "1.5", "2", "3", "4", "5", "8")
    mapping = keyed(
        "symptoms",
        ("year", "diameter_cm"),
        [(y, k) for y in ("1990", "2000") for k in symptom_knots],
    )
    symptoms = tuple(
        tuple(number(mapping[y, k]["annual_probability"], 1) for k in symptom_knots)
        for y in ("1990", "2000")
    )
    if any(any(b < a for a, b in zip(row, row[1:], strict=False)) for row in symptoms):
        raise ValueError("Symptom curves must be non-decreasing")
    intervals = ("first", "annual", "biennial", "triennial")
    mapping = keyed(
        "specificity",
        ("age_lower", "interval"),
        [(a, i) for a in ("30", "40", "50", "65") for i in intervals],
    )
    specificity = tuple(
        tuple(number(mapping[a, i]["specificity"], 1) for i in intervals)
        for a in ("30", "40", "50", "65")
    )
    performance_keys: list[tuple[str, ...]] = [
        (m, a, i)
        for m in ("film", "digital")
        for a in (("30", "40", "50", "65") if m == "film" else ("25", "40", "50", "65"))
        for i in intervals
    ]
    performance_map = keyed(
        "mammography_performance",
        ("modality", "age_lower", "interval"),
        performance_keys,
    )
    performance = tuple(
        tuple(
            number(performance_map[k][column], 1)
            for column in ("sensitivity_invasive", "sensitivity_in_situ", "specificity")
        )
        for k in performance_keys
    )
    density_keys = [(str(a), d) for a in DENSITY_AGES for d in DENSITIES]
    prevalence_map = keyed("density_prevalence", ("age_lower", "density"), density_keys)
    risk_map = keyed("density_relative_risk", ("age_lower", "density"), density_keys)
    prevalence = tuple(
        tuple(number(prevalence_map[str(a), d]["probability"], 1) for d in DENSITIES)
        for a in DENSITY_AGES
    )
    risks = tuple(
        tuple(number(risk_map[str(a), d]["relative_risk"]) for d in DENSITIES)
        for a in DENSITY_AGES
    )
    if any(r <= 0 for row in risks for r in row):
        raise ValueError("Density relative risks must be positive")
    transition_map = keyed(
        "density_transitions",
        ("age", "from_density", "to_density"),
        [
            (str(a), d, e)
            for a in DENSITY_AGES[1:]
            for d in DENSITIES
            for e in DENSITIES
        ],
    )
    transitions = tuple(
        tuple(
            tuple(
                number(transition_map[str(a), d, e]["probability"], 1)
                for e in DENSITIES
            )
            for d in DENSITIES
        )
        for a in DENSITY_AGES[1:]
    )
    if not np.allclose(transitions, derive_transitions(prevalence), atol=1e-12, rtol=0):
        raise ValueError(
            "Density transitions do not reproduce normalized source marginals"
        )
    density_performance_keys = [
        (str(a), d, i) for a in (50, 65) for d in DENSITIES for i in intervals
    ]
    density_performance_map = keyed(
        "density_mammography",
        ("age_lower", "density", "interval"),
        density_performance_keys,
    )
    density_performance = tuple(
        tuple(
            number(density_performance_map[k][column], 1)
            for column in ("sensitivity_invasive", "sensitivity_in_situ", "specificity")
        )
        for k in density_performance_keys
    )
    utility_map = keyed(
        "baseline_utilities", ("age_lower",), [(str(a),) for a in (40, 50, 60, 70, 80)]
    )
    utilities = tuple(
        (float(a), number(utility_map[str(a),]["utility"], 1))
        for a in (40, 50, 60, 70, 80)
    )
    mapping = keyed(
        "subtypes",
        ("ajcc_group", "subtype"),
        [(g, s) for g in ("I", "IIA", "IIB", "III/IV") for s in SUBTYPES],
    )
    subtypes = tuple(
        tuple(number(mapping[g, s][f"{mode}_probability"], 1) for s in SUBTYPES)
        for g in ("I", "IIA", "IIB", "III/IV")
        for mode in ("screen_interval", "clinical")
    )
    if any(len(r) != 4 or abs(sum(r) - 1) > 1e-12 for r in subtypes):
        raise ValueError("Incomplete or unnormalized subtype table")
    curves = ()
    for name, subtypes_expected in (
        ("survival_er", ("ER+", "ER-")),
        ("survival_erher2", SUBTYPES),
    ):
        mapping = {}
        for r in tables[name]:
            key = tuple(r[k] for k in ("subtype", "stage", "age_group", "size_group"))
            if key in mapping:
                raise ValueError("Duplicate survival key")
            values = tuple(number(r[f"survival_year_{j}"], 1) for j in range(1, 21))
            if any(b > a for a, b in zip((1.0, *values), values, strict=False)):
                raise ValueError("Survival must be non-increasing")
            mapping[key] = values
        keys = [
            (s, st, a, z)
            for s in subtypes_expected
            for st in SURVIVAL_STAGES
            for a in AGE_GROUPS
            for z in SIZE_GROUPS
        ]
        if set(mapping) != set(keys):
            raise ValueError(f"Incomplete or unexpected survival strata: {name}")
        if name == "survival_erher2":
            curves = tuple(mapping[key] for key in keys)
            for subtype in SUBTYPES:
                for group in AGE_GROUPS:
                    reference = mapping[
                        subtype,
                        "distant",
                        "25-39" if group in AGE_GROUPS[:2] else "50-59",
                        "<2",
                    ]
                    if any(
                        mapping[subtype, "distant", group, size] != reference
                        for size in SIZE_GROUPS
                    ):
                        raise ValueError(
                            "Selected distant curves must have the documented under-50/50-plus age profiles"
                        )
    return InputData(
        ages,
        years,
        apc,
        cohorts,
        mortality,
        screening,
        symptoms,
        specificity,
        subtypes,
        curves,
        performance,
        utilities,
        prevalence,
        risks,
        transitions,
        density_performance,
    )
