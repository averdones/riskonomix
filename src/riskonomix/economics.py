"""Ledger valuation, paired economic comparisons, and valuation-only PSA.

Clinical simulation produces unpriced resource events and alive intervals. This
module never simulates disease or draws clinical randomness. Monetary results
use the currency and price year declared by the caller's configuration.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from types import MappingProxyType
from typing import Any, cast

import numpy as np
import polars as pl
from scipy.stats import t as student_t

from riskonomix import _progress as progress

KEYS = ["replication", "woman_id", "strategy"]
OUTCOMES = [
    "cost",
    "life_years",
    "qaly",
    "cost_undiscounted",
    "life_years_undiscounted",
    "qaly_undiscounted",
]


@dataclass(frozen=True, kw_only=True)
class ValuationSettings:
    """All prices, utility assumptions, and discount conventions for a run.

    ``age_bands`` are ascending lower boundaries for subsequent workup-price
    bands: (50, 65, 75) means <50, 50–64, 65–74, and 75+. Stage arrays follow
    ``stages``. A stage-decrement duration of -1 means until death/censoring.
    Temporary harm markers already contain their durations in the clinical
    ledger, so their duration is not configured a second time here.
    """

    cost_discount_rate: float
    health_discount_rate: float
    event_costs: Mapping[str, float]
    age_bands: tuple[float, ...]
    true_workup_costs: tuple[float, ...]
    false_biopsy_costs: tuple[float, ...]
    stages: tuple[str, ...]
    treatment_costs: tuple[float, ...]
    terminal_costs: tuple[float, ...]
    annual_followup_costs: tuple[float, ...]
    utility_ages: tuple[float, ...]
    utility_values: tuple[float, ...]
    stage_utility_decrements: tuple[float, ...]
    stage_decrement_durations: tuple[float, ...]
    harm_decrements: Mapping[str, float]
    utility_min: float
    utility_max: float
    prediction_costs: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # A frozen dataclass alone does not make an externally supplied dict or
        # list immutable. Copy and freeze every configurable container.
        for name in ("event_costs", "harm_decrements", "prediction_costs"):
            object.__setattr__(self, name, MappingProxyType(dict(getattr(self, name))))
        for name in (
            "age_bands",
            "true_workup_costs",
            "false_biopsy_costs",
            "stages",
            "treatment_costs",
            "terminal_costs",
            "annual_followup_costs",
            "utility_ages",
            "utility_values",
            "stage_utility_decrements",
            "stage_decrement_durations",
        ):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        if not self.stages or len(set(self.stages)) != len(self.stages):
            raise ValueError("Valuation stages must be nonempty and unique")
        for name in (
            "treatment_costs",
            "terminal_costs",
            "annual_followup_costs",
            "stage_utility_decrements",
            "stage_decrement_durations",
        ):
            if len(getattr(self, name)) != len(self.stages):
                raise ValueError(f"{name} must have one value per stage")
        for name in ("true_workup_costs", "false_biopsy_costs"):
            if len(getattr(self, name)) != len(self.age_bands) + 1:
                raise ValueError(f"{name} must have one value per age band")
        if any(
            b <= a for a, b in zip(self.age_bands, self.age_bands[1:], strict=False)
        ):
            raise ValueError("Workup age bands must be strictly increasing")
        if len(self.utility_ages) < 2 or len(self.utility_values) != len(
            self.utility_ages
        ):
            raise ValueError("Utility ages and values require matching age bands")
        if any(
            b <= a
            for a, b in zip(self.utility_ages, self.utility_ages[1:], strict=False)
        ):
            raise ValueError("Utility age bands must be strictly increasing")
        continuous_values = (
            self.cost_discount_rate,
            self.health_discount_rate,
            self.utility_min,
            self.utility_max,
            *self.utility_ages,
            *self.utility_values,
            *self.age_bands,
            *self.stage_decrement_durations,
        )
        if any(not np.isfinite(value) for value in continuous_values):
            raise ValueError(
                "Discount, age, utility, and duration inputs must be finite"
            )
        if self.utility_min > self.utility_max:
            raise ValueError("Utility bounds are reversed")
        if self.cost_discount_rate < 0 or self.health_discount_rate < 0:
            raise ValueError("Discount rates must be nonnegative")
        numeric = [
            *self.event_costs.values(),
            *self.true_workup_costs,
            *self.false_biopsy_costs,
            *self.treatment_costs,
            *self.terminal_costs,
            *self.annual_followup_costs,
            *self.stage_utility_decrements,
            *self.harm_decrements.values(),
            *self.prediction_costs.values(),
        ]
        if any(not np.isfinite(value) or value < 0 for value in numeric):
            raise ValueError("Prices and utility decrements must be finite/nonnegative")
        if any(d < 0 and d != -1 for d in self.stage_decrement_durations):
            raise ValueError("Stage decrement durations must be nonnegative or -1")


def _event_price(row: Mapping[str, Any], settings: ValuationSettings) -> float:
    resource = str(row["resource"])
    if resource == "prediction" and str(row["strategy"]) in settings.prediction_costs:
        return settings.prediction_costs[str(row["strategy"])]
    if resource in ("workup_true", "workup_false_biopsy"):
        band = int(np.searchsorted(settings.age_bands, float(row["age"]), side="right"))
        prices = (
            settings.true_workup_costs
            if resource == "workup_true"
            else settings.false_biopsy_costs
        )
        return prices[band]
    if resource in ("treatment", "terminal"):
        stage = str(row["stage"])
        if stage not in settings.stages:
            raise ValueError(f"Unknown event stage {stage!r} for {resource}")
        index = settings.stages.index(stage)
        prices = (
            settings.treatment_costs
            if resource == "treatment"
            else settings.terminal_costs
        )
        return prices[index]
    if resource not in settings.event_costs:
        raise ValueError(f"No configured unit price for resource {resource!r}")
    return settings.event_costs[resource]


def _utility_integral(
    row: Mapping[str, Any],
    markers: list[dict[str, Any]],
    settings: ValuationSettings,
) -> float:
    """Integrate clipped age utility and overlapping decrements exactly.

    Age utility is constant within configured age bands; harm and treatment decrements are constant
    on their overlap windows. Split at every boundary and at any bound crossing
    before trapezoidal integration. Discounting is applied separately at the
    clinical interval midpoint, with no further half-cycle correction.
    """
    start, end, age = float(row["start"]), float(row["end"]), float(row["age"])
    breaks = {start, end}
    active: list[tuple[float, float, float]] = []
    for marker in markers:
        left, right = max(start, float(marker["start"])), min(end, float(marker["end"]))
        if left < right:
            kind = str(marker["kind"])
            if kind not in settings.harm_decrements:
                raise ValueError(f"No utility decrement for harm {kind!r}")
            breaks.update((left, right))
            active.append((left, right, settings.harm_decrements[kind]))
    diagnosis = row.get("diagnosis_time")
    if diagnosis is not None and not np.isnan(diagnosis):
        stage = str(row.get("diagnosis_stage"))
        if stage not in settings.stages:
            raise ValueError(f"Unknown diagnosis stage {stage!r}")
        index = settings.stages.index(stage)
        duration = settings.stage_decrement_durations[index]
        left = max(start, float(diagnosis))
        right = end if duration == -1 else min(end, float(diagnosis) + duration)
        if left < right:
            breaks.update((left, right))
            active.append((left, right, settings.stage_utility_decrements[index]))
    for knot in settings.utility_ages:
        point = start + knot - age
        if start < point < end:
            breaks.add(point)
    total = 0.0
    points = sorted(breaks)
    for left, right in zip(points, points[1:], strict=False):
        midpoint = (left + right) / 2
        decrement = sum(amount for a, b, amount in active if a <= midpoint < b)
        band = max(
            0,
            int(
                np.searchsorted(
                    settings.utility_ages, age + midpoint - start, side="right"
                )
            )
            - 1,
        )
        utility = settings.utility_values[band] - decrement
        total += (right - left) * float(
            np.clip(utility, settings.utility_min, settings.utility_max)
        )
    return total


class _HarmWindows:
    """Search one branch's harms without changing their accumulation order."""

    def __init__(
        self, starts: Sequence[float], ends: Sequence[float], kinds: Sequence[str]
    ) -> None:
        self.markers = tuple(zip(starts, ends, kinds, strict=True))
        self.order = sorted(range(len(starts)), key=starts.__getitem__)
        self.starts = [starts[index] for index in self.order]
        self.maximum_ends: list[float] = []
        for index in self.order:
            self.maximum_ends.append(
                max(ends[index], self.maximum_ends[-1])
                if self.maximum_ends
                else ends[index]
            )

    def overlapping(
        self, start: float, end: float
    ) -> tuple[tuple[float, float, str], ...]:
        left = bisect_right(self.maximum_ends, start)
        right = bisect_left(self.starts, end)
        # Harm rows need not arrive in chronological order. Restore their input
        # order before the utility integrator sums simultaneous decrements.
        return tuple(
            self.markers[index]
            for index in sorted(self.order[left:right])
            if self.markers[index][1] > start
        )


def _interval_values(
    intervals: pl.DataFrame, harms: pl.DataFrame, settings: ValuationSettings
) -> pl.DataFrame:
    """Append valued columns with bounded Python working memory.

    The required output buffers grow with the ledger; input columns remain
    shared. Harm lists stay columnar, and only one branch is expanded at a time.
    Exact repeated interval patterns share a bounded, call-local cache.
    """
    grouped_harms = harms.group_by(KEYS, maintain_order=True).agg(
        pl.col("start"), pl.col("end"), pl.col("kind")
    )
    harm_index = {
        key: index for index, key in enumerate(grouped_harms.select(KEYS).iter_rows())
    }
    harm_lists = grouped_harms.select("start", "end", "kind")
    del grouped_harms

    @lru_cache(maxsize=16_384)
    def interval_value(
        start: float,
        end: float,
        age: float,
        diagnosis: float | None,
        stage: str | None,
        markers: tuple[tuple[float, float, str], ...],
    ) -> tuple[float, ...]:
        row = {
            "start": start,
            "end": end,
            "age": age,
            "diagnosis_time": diagnosis,
            "diagnosis_stage": stage,
        }
        midpoint = (start + end) / 2
        health_discount = (1 + settings.health_discount_rate) ** (-midpoint)
        qaly = _utility_integral(
            row,
            [{"start": a, "end": b, "kind": kind} for a, b, kind in markers],
            settings,
        )
        followup = 0.0
        followup_discounted = 0.0
        if diagnosis is not None:
            stage_index = settings.stages.index(str(stage))
            followup_start = max(start, diagnosis)
            if followup_start < end:
                followup = (end - followup_start) * settings.annual_followup_costs[
                    stage_index
                ]
                followup_discounted = followup * (1 + settings.cost_discount_rate) ** (
                    -(followup_start + end) / 2
                )
        return (
            midpoint,
            end - start,
            (end - start) * health_discount,
            qaly,
            qaly * health_discount,
            followup,
            followup_discounted,
        )

    names = (
        "midpoint",
        "life_years_undiscounted",
        "life_years",
        "qaly_undiscounted",
        "qaly",
        "cost_undiscounted",
        "cost",
    )
    values = np.empty((len(names), len(intervals)), dtype=np.float64)
    columns = [*KEYS, "start", "end", "age", "diagnosis_time", "diagnosis_stage"]
    previous_key = None
    windows = _HarmWindows((), (), ())
    for index, row in enumerate(
        progress.track(
            intervals.select(columns).iter_rows(),
            "Value alive intervals",
            len(intervals),
            "intervals",
        )
    ):
        replication, woman_id, strategy, start, end, age, diagnosis, stage = row
        key = (replication, woman_id, strategy)
        if key != previous_key:
            group_index = harm_index.get(key)
            windows = (
                _HarmWindows(*harm_lists.row(group_index))
                if group_index is not None
                else _HarmWindows((), (), ())
            )
            previous_key = key
        # NaN and null both mean no diagnosis in the public ledger contract.
        if diagnosis is not None and np.isnan(diagnosis):
            diagnosis = None
        values[:, index] = interval_value(
            start, end, age, diagnosis, stage, windows.overlapping(start, end)
        )
    return intervals.with_columns(
        [
            *(pl.Series(name, values[index]) for index, name in enumerate(names)),
            pl.lit("followup").alias("resource"),
        ]
    )


@progress.activity("Prepare and value clinical ledgers")
def value_ledgers(
    events: pl.DataFrame,
    intervals: pl.DataFrame,
    harms: pl.DataFrame,
    settings: ValuationSettings,
) -> dict[str, pl.DataFrame]:
    """Price a clinical ledger and return patient totals plus valued ledgers."""
    required = {
        "events": (events, [*KEYS, "time", "resource", "quantity", "age", "stage"]),
        "intervals": (
            intervals,
            [
                *KEYS,
                "start",
                "end",
                "state",
                "diagnosis_time",
                "diagnosis_stage",
                "age",
            ],
        ),
        "harms": (harms, [*KEYS, "start", "end", "kind"]),
    }
    for name, (frame, columns) in required.items():
        missing = set(columns) - set(frame.columns)
        if missing:
            raise ValueError(f"{name} ledger missing columns: {sorted(missing)}")
        if frame.select(pl.any_horizontal(pl.col(KEYS).is_null()).any()).item():
            raise ValueError(f"{name} ledger branch keys must not be null")
    for name, frame, columns in (
        ("events", events, ["time", "quantity", "age"]),
        ("intervals", intervals, ["start", "end", "age"]),
        ("harms", harms, ["start", "end"]),
    ):
        if not frame.select(
            pl.all_horizontal(
                pl.col(columns).cast(pl.Float64).is_finite().fill_null(False)
            ).all()
        ).item():
            raise ValueError(f"{name} ledger times and quantities must be finite")
    if (events["time"] < 0).any() or (events["quantity"] < 0).any():
        raise ValueError("Resource event times and quantities must be nonnegative")
    if ((intervals["start"] < 0) | (intervals["end"] <= intervals["start"])).any():
        raise ValueError("Alive intervals require 0 <= start < end")
    if (harms["end"] < harms["start"]).any():
        raise ValueError("Harm intervals cannot end before they start")

    @lru_cache(maxsize=16_384)
    def event_price(
        resource: str, age: float, stage: str | None, strategy: str
    ) -> float:
        return _event_price(
            {"resource": resource, "age": age, "stage": stage, "strategy": strategy},
            settings,
        )

    progress.detail("Price resource events from columnar records")
    unit_costs = np.empty(len(events), dtype=np.float64)
    for index, row in enumerate(
        progress.track(
            events.select("resource", "age", "stage", "strategy").iter_rows(),
            "Price resource events",
            len(events),
            "events",
        )
    ):
        unit_costs[index] = event_price(*row)
    valued_events = (
        events.with_columns(pl.Series("unit_cost", unit_costs, dtype=pl.Float64))
        .with_columns(
            (pl.col("unit_cost") * pl.col("quantity")).alias("cost_undiscounted"),
            pl.lit(1 + settings.cost_discount_rate)
            .pow(-pl.col("time"))
            .alias("discount_factor"),
        )
        .with_columns(
            (pl.col("cost_undiscounted") * pl.col("discount_factor")).alias("cost")
        )
    )

    progress.detail("Value columnar intervals and temporary harm overlaps")
    valued_intervals = _interval_values(intervals, harms, settings)
    progress.stage("Aggregate economic results")
    progress.detail("Total per-woman health outcomes")
    patients = (
        pl.concat([events.select(KEYS), intervals.select(KEYS)]).unique().sort(KEYS)
    )
    health_columns = [
        "life_years",
        "qaly",
        "life_years_undiscounted",
        "qaly_undiscounted",
    ]
    health = valued_intervals.group_by(KEYS).agg(pl.col(health_columns).sum())
    patients = patients.join(
        health, on=KEYS, how="left", validate="1:1", maintain_order="left"
    ).with_columns(pl.col(health_columns).fill_null(0))
    progress.detail("Total per-woman costs and reconcile cost categories")
    cost_columns = [*KEYS, "resource", "cost", "cost_undiscounted"]
    all_costs = pl.concat(
        [valued_events.select(cost_columns), valued_intervals.select(cost_columns)]
    )
    categories = sorted(
        set(settings.event_costs)
        | {"followup", "workup_true", "workup_false_biopsy", "treatment", "terminal"}
        | set(all_costs["resource"].unique())
    )
    for outcome in ("cost", "cost_undiscounted"):
        suffix = "_undiscounted" if outcome.endswith("undiscounted") else ""
        category_columns = [f"cost_{resource}{suffix}" for resource in categories]
        grouped = all_costs.group_by(KEYS).agg(
            [
                pl.col(outcome)
                .filter(pl.col("resource") == resource)
                .sum()
                .alias(column)
                for resource, column in zip(categories, category_columns, strict=True)
            ]
        )
        patients = (
            patients.join(
                grouped, on=KEYS, how="left", validate="1:1", maintain_order="left"
            )
            .with_columns(pl.col(category_columns).fill_null(0))
            .with_columns(pl.sum_horizontal(category_columns).alias(outcome))
        )
    patients = patients.sort(KEYS)

    return {
        "patient_outcomes": patients,
        "valued_events": valued_events,
        "valued_intervals": valued_intervals,
    }


def _precision(values: Sequence[float], confidence_level: float) -> dict[str, Any]:
    array = np.asarray(values, dtype=float)
    mean = float(np.mean(array))
    count = len(array)
    if count < 2:
        return {
            "mean": mean,
            "se": None,
            "ci_lower": None,
            "ci_upper": None,
            "precision_status": "unavailable_fewer_than_two_replications",
        }
    se = float(np.std(array, ddof=1) / np.sqrt(count))
    width = float(student_t.ppf((1 + confidence_level) / 2, count - 1)) * se
    return {
        "mean": mean,
        "se": se,
        "ci_lower": mean - width,
        "ci_upper": mean + width,
        "precision_status": "paired_replication_t_interval",
    }


def _icer(cost: float, qaly: float, *, reference: bool = False) -> dict[str, Any]:
    if reference:
        status, reason = (
            "reference",
            "Reference strategy has zero incremental outcomes.",
        )
    elif np.isclose(cost, 0, rtol=0, atol=1e-12) and np.isclose(
        qaly, 0, rtol=0, atol=1e-12
    ):
        status, reason = "equivalent", "Both incremental cost and QALYs are zero."
    elif np.isclose(qaly, 0, rtol=0, atol=1e-12):
        status = "same_effect_more_costly" if cost > 0 else "same_effect_less_costly"
        reason = "Incremental QALYs are zero; a cost-per-QALY ratio is undefined."
    elif cost <= 0 and qaly > 0:
        status, reason = "dominant", "More QALYs with no additional cost."
    elif cost >= 0 and qaly < 0:
        status, reason = "dominated", "Fewer QALYs with no cost savings."
    else:
        return {
            "icer": cost / qaly,
            "icer_status": (
                "more_effective_more_costly"
                if qaly > 0
                else "less_effective_less_costly"
            ),
            "icer_null_reason": None,
        }
    return {"icer": None, "icer_status": status, "icer_null_reason": reason}


def efficiency_frontier(strategy_means: pl.DataFrame) -> pl.DataFrame:
    """Find strong and extended dominance in cost/QALY space.

    Identical strategies are retained with an explicit equivalent status. Ties
    are represented on the geometric frontier by the first stable strategy ID.
    """
    frame = strategy_means.select("strategy", "cost", "qaly")
    if frame["strategy"].is_duplicated().any() or frame.is_empty():
        raise ValueError("Frontier requires one nonempty row per strategy")
    if frame["strategy"].null_count():
        raise ValueError("Frontier strategy IDs must not be null")
    if not np.isfinite(frame[["cost", "qaly"]].to_numpy().astype(float)).all():
        raise ValueError("Frontier outcomes must be finite")
    frame = frame.sort(["qaly", "cost", "strategy"])
    statuses = {}
    representatives: dict[tuple[float, float], str] = {}
    candidates = []
    for row in frame.to_dicts():
        strategy, cost, qaly = (
            str(row["strategy"]),
            float(row["cost"]),
            float(row["qaly"]),
        )
        dominators = frame.filter(
            (frame["cost"] <= cost)
            & (frame["qaly"] >= qaly)
            & ((frame["cost"] < cost) | (frame["qaly"] > qaly))
        )
        if not dominators.is_empty():
            statuses[strategy] = "strongly_dominated"
        elif (cost, qaly) in representatives:
            statuses[strategy] = "equivalent"
        else:
            representatives[cost, qaly] = strategy
            candidates.append(row)
    hull: list[dict[str, Any]] = []
    for row in candidates:
        while len(hull) >= 2:
            a, b = hull[-2], hull[-1]
            previous = (float(b["cost"]) - float(a["cost"])) / (
                float(b["qaly"]) - float(a["qaly"])
            )
            following = (float(row["cost"]) - float(b["cost"])) / (
                float(row["qaly"]) - float(b["qaly"])
            )
            if following > previous:
                break
            statuses[str(b["strategy"])] = "extendedly_dominated"
            hull.pop()
        hull.append(row)
    details = {}
    for index, row in enumerate(hull):
        strategy = str(row["strategy"])
        statuses[strategy] = "efficient"
        if index:
            previous = hull[index - 1]
            incremental_cost = float(row["cost"]) - float(previous["cost"])
            incremental_qaly = float(row["qaly"]) - float(previous["qaly"])
            details[strategy] = {
                "comparator": previous["strategy"],
                "incremental_cost": incremental_cost,
                "incremental_qaly": incremental_qaly,
                "icer": incremental_cost / incremental_qaly,
                "icer_status": "frontier_increment",
                "icer_null_reason": None,
            }
    null_reasons = {
        "efficient": "The least-cost efficient strategy has no preceding frontier comparator.",
        "strongly_dominated": "A selected strategy provides at least as many QALYs at no greater cost, with one strict improvement.",
        "extendedly_dominated": "A combination of other strategies provides QALYs at a lower or equal incremental cost per QALY.",
        "equivalent": "Another selected strategy has identical costs and QALYs; their incremental QALYs are zero.",
    }
    result = []
    for row in frame.to_dicts():
        strategy = str(row["strategy"])
        result.append(
            {
                **row,
                "frontier_status": statuses[strategy],
                "comparator": None,
                "incremental_cost": None,
                "incremental_qaly": None,
                "icer": None,
                "icer_status": (
                    "frontier_origin"
                    if statuses[strategy] == "efficient"
                    else statuses[strategy]
                ),
                "icer_null_reason": null_reasons[statuses[strategy]],
                **details.get(strategy, {}),
            }
        )
    return pl.from_dicts(
        result,
        schema_overrides={
            "comparator": pl.String,
            "icer_null_reason": pl.String,
            "incremental_cost": pl.Float64,
            "incremental_qaly": pl.Float64,
            "icer": pl.Float64,
        },
        infer_schema_length=None,
    )


@progress.activity("Aggregate and compare economic outcomes")
def analyze_outcomes(
    patient_outcomes: pl.DataFrame,
    reference: str,
    wtp_values: Sequence[float],
    confidence_level: float = 0.95,
) -> dict[str, pl.DataFrame]:
    """Calculate economics using paired replication means for Monte Carlo SEs.

    ``summary`` separates average cohort totals (replication totals averaged)
    from total computational sample size and per-woman means. Precision is
    simulation precision, not a parameter-uncertainty interval.
    """
    if not 0 < confidence_level < 1:
        raise ValueError("confidence_level must lie strictly between zero and one")
    if (
        patient_outcomes.is_empty()
        or patient_outcomes.select(KEYS).is_duplicated().any()
    ):
        raise ValueError("Patient outcomes must have exactly one row per branch")
    if not np.isfinite(patient_outcomes[OUTCOMES].to_numpy().astype(float)).all():
        raise ValueError("Economic outcomes must be finite")
    if patient_outcomes.select(pl.any_horizontal(pl.col(KEYS).is_null()).any()).item():
        raise ValueError("Patient branch keys must not be null")
    strategies = sorted(patient_outcomes["strategy"].unique())
    if reference not in strategies:
        raise ValueError("Reference strategy is absent from patient outcomes")
    identities = {
        strategy: set(
            patient_outcomes.filter(pl.col("strategy") == strategy)
            .select("replication", "woman_id")
            .iter_rows()
        )
        for strategy in strategies
    }
    if any(values != identities[reference] for values in identities.values()):
        raise ValueError("Paired strategies must contain identical women/replications")
    if any(not np.isfinite(value) or value < 0 for value in wtp_values):
        raise ValueError("Willingness-to-pay values must be finite and nonnegative")
    progress.detail("Calculate replication means and cohort totals")
    replication = (
        patient_outcomes.sort(KEYS)
        .group_by(["replication", "strategy"], maintain_order=True)
        .agg(pl.col(OUTCOMES).mean(), pl.len().cast(pl.Int64).alias("cohort_size"))
        .with_columns(
            [
                (pl.col(outcome) * pl.col("cohort_size")).alias(
                    f"cohort_total_{outcome}"
                )
                for outcome in OUTCOMES
            ]
        )
    )
    totals = (
        patient_outcomes.sort(KEYS)
        .group_by("strategy")
        .agg(
            [
                pl.col(outcome).sum().alias(f"computational_total_{outcome}")
                for outcome in OUTCOMES
            ]
        )
    )
    return analyze_replications(
        replication, totals, reference, wtp_values, confidence_level
    )


def analyze_replications(
    replication: pl.DataFrame,
    computational_totals: pl.DataFrame,
    reference: str,
    wtp_values: Sequence[float],
    confidence_level: float = 0.95,
) -> dict[str, pl.DataFrame]:
    """Reanalyze sufficient paired aggregates, without individual ledgers or RNG."""
    if (
        not 0 < confidence_level < 1
        or not wtp_values
        or any(not np.isfinite(v) or v < 0 for v in wtp_values)
    ):
        raise ValueError("Invalid confidence level or willingness-to-pay values")
    if (
        replication.is_empty()
        or replication.select("replication", "strategy").is_duplicated().any()
    ):
        raise ValueError(
            "Replication outcomes must have unique strategy/replication keys"
        )
    if not np.isfinite(replication.select(OUTCOMES).to_numpy()).all():
        raise ValueError("Replication outcomes must be finite")
    strategies = sorted(replication["strategy"].unique())
    if reference not in strategies:
        raise ValueError("Reference strategy is absent from replication outcomes")
    reference_counts = (
        replication.filter(pl.col("strategy") == reference)
        .select("replication", "cohort_size")
        .sort("replication")
    )
    for strategy in strategies:
        counts = (
            replication.filter(pl.col("strategy") == strategy)
            .select("replication", "cohort_size")
            .sort("replication")
        )
        if not counts.equals(reference_counts) or (counts["cohort_size"] <= 0).any():
            raise ValueError("Paired replication populations disagree")
    replication = replication.select(
        "replication",
        "strategy",
        "cohort_size",
        *OUTCOMES,
        *[f"cohort_total_{v}" for v in OUTCOMES],
    )
    progress.detail("Summarize strategy outcomes")
    summary = (
        replication.group_by("strategy")
        .agg(
            pl.len().cast(pl.Int64).alias("replications"),
            pl.col("cohort_size").sum().alias("computational_sample_size"),
            pl.col("cohort_size").mean().alias("average_cohort_size"),
            pl.col(OUTCOMES).mean(),
            *[
                pl.col(f"cohort_total_{outcome}")
                .mean()
                .alias(f"average_cohort_total_{outcome}")
                for outcome in OUTCOMES
            ],
        )
        .join(
            computational_totals,
            on="strategy",
            validate="1:1",
        )
        .sort("strategy")
    )
    reference_rep = replication.filter(pl.col("strategy") == reference).select(
        "replication",
        *[pl.col(outcome).alias(f"reference_{outcome}") for outcome in OUTCOMES],
    )
    replication = (
        replication.join(
            reference_rep,
            on="replication",
            how="left",
            validate="m:1",
            maintain_order="left",
        )
        .with_columns(
            pl.lit(reference).alias("reference"),
            *[
                (pl.col(outcome) - pl.col(f"reference_{outcome}")).alias(
                    f"incremental_{outcome}"
                )
                for outcome in OUTCOMES
            ],
        )
        .drop([f"reference_{outcome}" for outcome in OUTCOMES])
    )
    progress.detail(
        "Calculate paired differences, confidence intervals, ICERs and net monetary benefit"
    )
    increments = []
    nmb_rows = []
    for strategy in strategies:
        strategy_rep = replication.filter(pl.col("strategy") == strategy).sort(
            "replication"
        )
        paired = strategy_rep.select(
            [pl.col(f"incremental_{outcome}").alias(outcome) for outcome in OUTCOMES]
        )
        row = {
            "strategy": strategy,
            "reference": reference,
            "replications": len(paired),
            "confidence_level": confidence_level,
        }
        for outcome in OUTCOMES:
            for stat, value in _precision(
                paired[outcome].to_list(), confidence_level
            ).items():
                row[
                    f"incremental_{outcome}" if stat == "mean" else f"{outcome}_{stat}"
                ] = value
        row.update(
            _icer(
                float(row["incremental_cost"]),
                float(row["incremental_qaly"]),
                reference=strategy == reference,
            )
        )
        increments.append(row)
        for wtp in wtp_values:
            strategy_nmb = wtp * strategy_rep["qaly"] - strategy_rep["cost"]
            incremental_nmb = wtp * paired["qaly"] - paired["cost"]
            stats = _precision(incremental_nmb.to_list(), confidence_level)
            nmb_rows.append(
                {
                    "strategy": strategy,
                    "reference": reference,
                    "wtp": wtp,
                    "nmb": float(cast(float, strategy_nmb.mean())),
                    "incremental_nmb": stats.pop("mean"),
                    **{f"incremental_nmb_{key}": value for key, value in stats.items()},
                }
            )
    progress.detail("Calculate the cost-effectiveness frontier")
    return {
        "summary": summary,
        "economic_totals": computational_totals.sort("strategy"),
        "replication_outcomes": replication,
        "incremental_outcomes": pl.from_dicts(
            increments,
            infer_schema_length=None,
            schema_overrides={
                "icer": pl.Float64,
                "icer_null_reason": pl.String,
                **{
                    f"{outcome}_{stat}": pl.Float64
                    for outcome in OUTCOMES
                    for stat in ("se", "ci_lower", "ci_upper")
                },
            },
        ),
        "nmb": pl.from_dicts(
            nmb_rows,
            infer_schema_length=None,
            schema_overrides={
                f"incremental_nmb_{stat}": pl.Float64
                for stat in ("se", "ci_lower", "ci_upper")
            },
        ),
        "frontier": efficiency_frontier(summary),
    }


def ceac_wtp_grid(wtp_values: Sequence[float], points: int) -> tuple[float, ...]:
    """Dense evaluation grid retaining every configured summary threshold."""
    values = np.asarray(wtp_values, dtype=float)
    if values.ndim != 1 or not values.size or not np.isfinite(values).all():
        raise ValueError("CEAC requires a nonempty sequence of finite WTP values")
    if (values < 0).any():
        raise ValueError("Willingness-to-pay values must be nonnegative")
    if isinstance(points, bool) or not isinstance(points, int) or points < 2:
        raise ValueError("CEAC grid points must be an integer of at least two")
    return tuple(
        np.union1d(values, np.linspace(values.min(), values.max(), points)).tolist()
    )


@progress.activity("Calculate cost-effectiveness acceptability curves", log=True)
def calculate_ceac(
    draw_strategy_outcomes: pl.DataFrame, wtp_values: Sequence[float]
) -> pl.DataFrame:
    """Per-draw strategy means determine winners; exact NMB ties share credit."""
    frame = draw_strategy_outcomes
    if frame.is_empty() or frame.select("draw", "strategy").is_duplicated().any():
        raise ValueError("CEAC requires one row per draw and strategy")
    if frame.select(
        pl.any_horizontal(pl.col("draw", "strategy").is_null()).any()
    ).item():
        raise ValueError("CEAC draw and strategy keys must not be null")
    if not np.isfinite(frame[["cost", "qaly"]].to_numpy().astype(float)).all():
        raise ValueError("CEAC outcomes must be finite")
    strategies = sorted(frame["strategy"].unique())
    if any(
        set(group["strategy"]) != set(strategies) for _, group in frame.group_by("draw")
    ):
        raise ValueError("Every PSA draw must contain every selected strategy")
    cost = (
        frame.pivot(index="draw", on="strategy", values="cost")
        .sort("draw")
        .select(strategies)
    )
    qaly = (
        frame.pivot(index="draw", on="strategy", values="qaly")
        .sort("draw")
        .select(strategies)
    )
    costs, qalys = cost.to_numpy(), qaly.to_numpy()
    records = []
    for wtp in wtp_values:
        if not np.isfinite(wtp) or wtp < 0:
            raise ValueError("Willingness-to-pay values must be finite and nonnegative")
        nmb = wtp * qalys - costs
        winners = np.isclose(nmb, nmb.max(axis=1, keepdims=True), rtol=0, atol=1e-9)
        probabilities = (winners / winners.sum(axis=1, keepdims=True)).mean(axis=0)
        expected_nmb = nmb.mean(axis=0)
        for index, strategy in enumerate(strategies):
            records.append(
                {
                    "wtp": wtp,
                    "strategy": strategy,
                    "probability_best": float(probabilities[index]),
                    "expected_nmb": float(expected_nmb[index]),
                    "highest_expected_nmb": bool(
                        np.isclose(
                            expected_nmb[index], expected_nmb.max(), rtol=0, atol=1e-9
                        )
                    ),
                    "highest_probability_best": bool(
                        np.isclose(
                            probabilities[index],
                            probabilities.max(),
                            rtol=0,
                            atol=1e-12,
                        )
                    ),
                    "draws": len(cost),
                }
            )
    return pl.DataFrame(records)


@progress.activity("Prepare valuation PSA and summarize uncertainty")
def run_valuation_psa(
    patient_outcomes: pl.DataFrame,
    valued_events: pl.DataFrame,
    reference: str,
    wtp_values: Sequence[float],
    draws: int,
    seed: int,
    screening_multiplier_sd: float,
    prediction_multiplier_sd: float,
    *,
    ceac_points: int,
) -> dict[str, pl.DataFrame]:
    """Reprice fixed pathways with independent shared lognormal price vectors.

    Multipliers have mean one and the supplied standard deviation. A draw's
    screening and prediction multipliers apply to every strategy and replication.
    Only those event categories vary; all clinical outcomes remain fixed.
    """
    if draws < 1 or seed < 0:
        raise ValueError("PSA requires a positive draw count and nonnegative seed")
    if any(
        not np.isfinite(value) or value < 0
        for value in (screening_multiplier_sd, prediction_multiplier_sd)
    ):
        raise ValueError(
            "PSA multiplier standard deviations must be finite/nonnegative"
        )
    if (
        patient_outcomes.is_empty()
        or patient_outcomes.select(KEYS).is_duplicated().any()
    ):
        raise ValueError("PSA patient outcomes must contain one row per branch")
    if patient_outcomes.select(pl.any_horizontal(pl.col(KEYS).is_null()).any()).item():
        raise ValueError("Patient branch keys must not be null")
    if not np.isfinite(
        patient_outcomes.select("cost", "qaly").to_numpy().astype(float)
    ).all():
        raise ValueError("PSA outcomes must be finite")
    if not np.isfinite(valued_events["cost"].to_numpy().astype(float)).all():
        raise ValueError("PSA event costs must be finite")
    if valued_events.select(pl.any_horizontal(pl.col(KEYS).is_null()).any()).item():
        raise ValueError("PSA event branch keys must not be null")
    if not valued_events.join(
        patient_outcomes.select(KEYS), on=KEYS, how="anti"
    ).is_empty():
        raise ValueError("PSA event lacks a patient branch")
    strategies = sorted(patient_outcomes["strategy"].unique())
    if reference not in strategies:
        raise ValueError("PSA reference strategy is absent")
    rep_keys = ["replication", "strategy"]
    rep_means = (
        patient_outcomes.sort(KEYS)
        .group_by(rep_keys, maintain_order=True)
        .agg(pl.col("cost", "qaly").mean(), pl.len().alias("cohort_size"))
    )
    for resource in ("screening", "prediction"):
        totals = (
            valued_events.filter(pl.col("resource") == resource)
            .sort(
                [
                    key
                    for key in [*KEYS, "time", "boundary_order", "cost"]
                    if key in valued_events.columns
                ]
            )
            .group_by(rep_keys, maintain_order=True)
            # Aggregate each ordered list once: parallel hash reductions can
            # change the last bits of floating-point sums between workers.
            .agg(pl.col("cost").implode().list.sum().alias(f"cost_{resource}"))
        )
        rep_means = rep_means.join(
            totals, on=rep_keys, how="left", validate="1:1", maintain_order="left"
        ).with_columns(
            (pl.col(f"cost_{resource}").fill_null(0) / pl.col("cohort_size")).alias(
                f"cost_{resource}"
            )
        )
    return valuation_psa_from_components(
        rep_means,
        reference,
        wtp_values,
        draws,
        seed,
        screening_multiplier_sd,
        prediction_multiplier_sd,
        ceac_points=ceac_points,
    )


def valuation_psa_from_components(
    rep_means: pl.DataFrame,
    reference: str,
    wtp_values: Sequence[float],
    draws: int,
    seed: int,
    screening_multiplier_sd: float,
    prediction_multiplier_sd: float,
    *,
    ceac_points: int,
) -> dict[str, pl.DataFrame]:
    """Shared price calculation from retained replication-level components."""
    strategies = sorted(rep_means["strategy"].unique())
    if reference not in strategies or draws < 1 or seed < 0:
        raise ValueError("Invalid price PSA reference or draw settings")
    if any(
        not np.isfinite(v) or v < 0
        for v in (screening_multiplier_sd, prediction_multiplier_sd)
    ):
        raise ValueError("Invalid price uncertainty")
    means = {
        row["strategy"]: row
        for row in rep_means.group_by("strategy")
        .agg(pl.col("cost", "qaly", "cost_screening", "cost_prediction").mean())
        .iter_rows(named=True)
    }
    reference_prediction = float(means[reference]["cost_prediction"])
    draw_rows = []
    outcome_rows = []
    for draw in progress.track(range(draws), "Valuation PSA", draws, "price draws"):
        # Dedicated domain identifier separates PSA from histories and scores;
        # each draw has its own key, so prefixes remain stable when draws grow.
        rng = np.random.default_rng(np.random.SeedSequence([seed, 0x505341, draw]))
        multipliers = []
        for sd in (screening_multiplier_sd, prediction_multiplier_sd):
            sigma = float(np.sqrt(np.log1p(sd**2)))
            multipliers.append(float(rng.lognormal(-(sigma**2) / 2, sigma)))
        screening_multiplier, prediction_multiplier = multipliers
        draw_rows.append(
            {
                "draw": draw,
                "screening_multiplier": screening_multiplier,
                "prediction_multiplier": prediction_multiplier,
            }
        )
        for strategy in strategies:
            base = means[strategy]
            cost = (
                float(base["cost"])
                + (screening_multiplier - 1) * float(base["cost_screening"])
                + (prediction_multiplier - 1) * float(base["cost_prediction"])
            )
            outcome_rows.append(
                {
                    "draw": draw,
                    "strategy": strategy,
                    "cost": cost,
                    "qaly": float(base["qaly"]),
                }
            )
    progress.detail("Summarize PSA costs and incremental outcomes")
    draw_outcomes = pl.DataFrame(outcome_rows)
    reference_draws = draw_outcomes.filter(pl.col("strategy") == reference).select(
        "draw",
        pl.col("cost").alias("reference_cost"),
        pl.col("qaly").alias("reference_qaly"),
    )
    draw_outcomes = (
        draw_outcomes.join(
            reference_draws,
            on="draw",
            how="left",
            validate="m:1",
            maintain_order="left",
        )
        .with_columns(
            (pl.col("cost") - pl.col("reference_cost")).alias("incremental_cost"),
            (pl.col("qaly") - pl.col("reference_qaly")).alias("incremental_qaly"),
        )
        .drop("reference_cost", "reference_qaly")
    )
    summary_rows = []
    for strategy in strategies:
        subset = draw_outcomes.filter(pl.col("strategy") == strategy)
        prediction_difference = (
            float(means[strategy]["cost_prediction"]) - reference_prediction
        )
        summary_rows.append(
            {
                "strategy": strategy,
                "reference": reference,
                "draws": draws,
                "mean_cost": float(cast(float, subset["cost"].mean())),
                "mean_incremental_cost": float(
                    cast(float, subset["incremental_cost"].mean())
                ),
                "incremental_cost_p025": float(
                    cast(
                        float,
                        subset["incremental_cost"].quantile(
                            0.025, interpolation="linear"
                        ),
                    )
                ),
                "incremental_cost_p975": float(
                    cast(
                        float,
                        subset["incremental_cost"].quantile(
                            0.975, interpolation="linear"
                        ),
                    )
                ),
                "prediction_price_cancels": bool(
                    np.isclose(prediction_difference, 0, rtol=0, atol=1e-12)
                ),
                "incremental_prediction_cost_multiplier_coefficient": prediction_difference,
            }
        )
    return {
        "psa_components": rep_means,
        "psa_draws": pl.DataFrame(draw_rows),
        "psa_strategy_outcomes": draw_outcomes,
        "ceac": calculate_ceac(draw_outcomes, ceac_wtp_grid(wtp_values, ceac_points)),
        "psa_summary": pl.DataFrame(summary_rows),
    }


# Public paired-replication precision contract for application analyses.
replication_precision = _precision
