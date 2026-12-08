"""Read-only reconciliation of saved bundles, independent of simulation."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict
from pathlib import Path

import numpy as np
import polars as pl
from polars.testing import assert_frame_equal
from scipy.special import ndtri

from riskonomix import StudyResults
from riskonomix.allocation_diagnostics import metrics
from riskonomix.auc import AUCLaw, construct_law
from riskonomix.config import (
    AUCDefinition,
    EmpiricalDefinition,
    ROCDefinition,
    Settings,
)
from riskonomix.density import density_at, validate_trajectory
from riskonomix.detection import DetectionModel, curve_constraints, target_spec
from riskonomix.empirical import (
    construction_from_dict as empirical_construction_from_dict,
)
from riskonomix.empirical import input_metadata as empirical_input_metadata
from riskonomix.empirical import load_empirical
from riskonomix.inputs import (
    AGE_GROUPS,
    SIZE_GROUPS,
    SUBTYPES,
    input_hashes,
    load_inputs,
)
from riskonomix.persistence import read_json
from riskonomix.prediction import (
    AUC_ELIGIBLE,
    CINDEX_ELIGIBLE,
    Endpoint,
    binary_auc,
    family_diagnostics,
)
from riskonomix.roc import ROCCurve, curve_csv, load_roc
from riskonomix.score_scale import ScoreTransform, distribution_rows, resolve_cutoffs
from riskonomix.tables import records_frame


def _inspect_episodes(histories: pl.DataFrame, config: Settings) -> dict[str, set[int]]:
    episode_ids = {}
    for row in histories.select(
        "woman_id", "density", "episodes", "other_death_age"
    ).iter_rows(named=True):
        validate_trajectory(tuple(row["density"]))
        if bool(row["density"]) != config.density.enabled:
            raise ValueError("History density mechanism is inconsistent")
        previous = None
        episodes = list(row["episodes"])
        ids = set()
        for index, episode in enumerate(episodes):
            onset = episode["onset_age"]
            trajectory = list(episode["trajectory"])
            if (
                episode["episode_id"] != index
                or not trajectory
                or not config.population.preparation_age
                < onset
                <= config.population.maximum_age
            ):
                raise ValueError("Invalid episode identifier, onset or trajectory")
            if row["other_death_age"] is not None and onset >= row["other_death_age"]:
                raise ValueError("Episode starts at or after background death")
            if previous is not None and (
                not previous["lmp"]
                or previous["regression_age"] is None
                or onset <= previous["regression_age"]
            ):
                raise ValueError("Later onset requires prior LMP regression")
            if (
                trajectory[0]["age"] != onset
                or trajectory[0]["diameter"] != config.disease.initial_diameter_cm
            ):
                raise ValueError("New onset must start without same-interval growth")
            ages = [tumor["age"] for tumor in trajectory]
            if not np.allclose(np.diff(ages), config.disease.cycle_years):
                raise ValueError("Episode trajectory is off the six-month grid")
            resolved = [tumor["age"] for tumor in trajectory if tumor["resolved"]]
            if resolved != (
                [] if episode["regression_age"] is None else [episode["regression_age"]]
            ):
                raise ValueError("Episode regression and trajectory disagree")
            distant = next(
                (tumor["age"] for tumor in trajectory if tumor["stage"] == "distant"),
                None,
            )
            if distant != episode["distant_age"]:
                raise ValueError("Episode distant progression and trajectory disagree")
            ids.add(index)
            previous = episode
        episode_ids[row["woman_id"]] = ids
    return episode_ids


def _inspect_clinical_calibration(
    result: StudyResults, config: Settings
) -> dict[str, object]:
    table = result.clinical_calibration()
    keys = ["stage", "age_group", "size_group", "subtype"]
    expected = {
        (stage, age, size, subtype)
        for stage in config.treatment.stages
        for age in AGE_GROUPS
        for size in (SIZE_GROUPS[:1] if stage == "in_situ" else SIZE_GROUPS)
        for subtype in SUBTYPES
    }
    if (
        table.select(keys).is_duplicated().any()
        or set(table[keys].iter_rows()) != expected
    ):
        raise ValueError("Clinical calibration has missing or duplicate strata")
    probabilities = [
        "cure",
        "baseline_cure",
        "fully_cured_survival",
        "uncured_survival",
        "baseline_target",
        "treated_target",
    ]
    if not table["success"].all(ignore_nulls=False) or any(
        not table[name].is_between(0, 1).all(ignore_nulls=False)
        for name in probabilities
    ):
        raise ValueError("Clinical calibration includes undefined fits")
    if not table["reference_tumors"].eq(
        config.clinical_calibration.reference_tumors
    ).all(ignore_nulls=False) or not table["contributing_tumors"].is_between(
        1, config.clinical_calibration.reference_tumors
    ).all(ignore_nulls=False):
        raise ValueError("Clinical calibration reference counts do not reconcile")
    for prefix, target in (("baseline_", "baseline_target"), ("", "treated_target")):
        fit = table[f"{prefix}cure"]
        residual = (
            fit * table["fully_cured_survival"]
            + (1 - fit) * table["uncured_survival"]
            - table[target]
        )
        if not np.allclose(
            residual, table[f"{prefix}residual"], atol=1e-12, rtol=1e-10
        ):
            raise ValueError("Clinical calibration mixture residuals do not reconcile")
        statuses = table[f"{prefix}status"]
        if (
            not statuses.is_in(["interior", "lower_boundary", "upper_boundary"]).all(
                ignore_nulls=False
            )
            or not fit.filter(statuses == "lower_boundary")
            .eq(0)
            .all(ignore_nulls=False)
            or not fit.filter(statuses == "upper_boundary")
            .eq(1)
            .all(ignore_nulls=False)
        ):
            raise ValueError(
                "Clinical calibration boundary status disagrees with cure probability"
            )
        raw = (table[target] - table["uncured_survival"]) / (
            table["fully_cured_survival"] - table["uncured_survival"]
        )
        if not np.allclose(
            raw,
            table[f"{prefix}raw_cure"],
            atol=config.clinical_calibration.match_tolerance,
            rtol=0,
        ):
            raise ValueError("Unbounded cure probabilities do not reconcile")
        if not np.allclose(
            table[f"{prefix}achieved_survival"],
            table[target] + residual,
            atol=config.clinical_calibration.match_tolerance,
            rtol=0,
        ):
            raise ValueError("Achieved cure-mixture survival does not reconcile")
        if (
            not table[f"{prefix}target_matched"]
            .eq(residual.abs() <= config.clinical_calibration.match_tolerance)
            .all(ignore_nulls=False)
        ):
            raise ValueError("Cure target-matched indicators do not reconcile")
    if (
        not table["calculation_defined"].eq(table["success"]).all(ignore_nulls=False)
        or not table["boundary_solution"]
        .eq(table["cure"].is_in([0.0, 1.0]))
        .all(ignore_nulls=False)
        or not table["terminal_diagnosis_weight"].ge(0).all(ignore_nulls=False)
        or not np.allclose(table["residual_pp"], table["residual"] * 100)
    ):
        raise ValueError(
            "Cure calculation/boundary/terminal diagnostics do not reconcile"
        )
    metadata = read_json(result.output_dir / "metadata" / "clinical_calibration.json")
    if (
        metadata["retained_study_women"] != 0
        or metadata["reference_tumors"] != config.clinical_calibration.reference_tumors
    ):
        raise ValueError(
            "Clinical calibration references must remain separate from retained women"
        )
    return metadata


def _inspect_detection(result: StudyResults, config: Settings) -> dict[str, object]:
    metadata = read_json(result.output_dir / "metadata/detection_calibration.json")
    model = DetectionModel(**metadata["model"])
    if (
        model.mechanism != config.detection.mechanism
        or model.density_specific != config.density.enabled
        or metadata["retained_study_women"] != 0
    ):
        raise ValueError("Detection mechanism or reference accounting is inconsistent")
    saved_curves = result.table("detection_curves")
    expected_curves = records_frame("detection_curves", model.records())
    assert_frame_equal(saved_curves, expected_curves.select(saved_curves.columns))
    inputs = load_inputs(str(result.output_dir / "metadata/inputs"))
    if model.mechanism == "registry_2013_film":
        if (
            not result.detection_calibration().is_empty()
            or not result.detection_validation().is_empty()
        ):
            raise ValueError("Historical film must not claim a digital calibration")
        return metadata
    if not metadata["optimizer_success"] or not metadata["calculation_defined"]:
        raise ValueError("Undefined detection calibration")
    _, constraints = curve_constraints(inputs, len(model.curves))
    free = np.array(model.curves)[:, :4].ravel()
    if np.any(constraints.A @ free < constraints.lb - 1e-8):
        raise ValueError("Detection curves violate the symptom-probability constraints")
    target_keys, target_values = target_spec(config, inputs)
    expected = set(target_keys)
    target_map = dict(zip(target_keys, target_values, strict=True))
    for role, count in (
        ("calibration", config.detection_calibration.reference_histories),
        ("validation", config.detection_calibration.validation_histories),
    ):
        table = result.table(f"detection_{role}")
        keys = ["age_group", "density", "interval", "cancer_type"]
        tuples = list(table[keys].iter_rows())
        if len(tuples) != len(expected) or set(tuples) != expected:
            raise ValueError("Missing or duplicate detection targets")
        if (
            not table["calculation_defined"].all(ignore_nulls=False)
            or not table["reference_histories"].eq(count).all(ignore_nulls=False)
            or not table["reference_role"].eq(role).all(ignore_nulls=False)
            or not table["contributing_histories"]
            .is_between(1, count)
            .all(ignore_nulls=False)
            or not table["achieved"].is_between(0, 1).all(ignore_nulls=False)
            or not table["cancer_weight"].gt(0).all(ignore_nulls=False)
            or not np.allclose(table["target"], [target_map[k] for k in tuples])
        ):
            raise ValueError(
                "Detection support, probabilities or sources do not reconcile"
            )
        residual = table["achieved"] - table["target"]
        if not np.allclose(
            table["difference_pp"], residual * 100, atol=1e-8
        ) or not table["target_matched"].eq(
            residual.abs() <= config.detection_calibration.match_tolerance
        ).all(ignore_nulls=False):
            raise ValueError("Detection target-matching diagnostics do not reconcile")
    return metadata


def _inspect_density(
    result: StudyResults, config: Settings, histories: pl.DataFrame
) -> None:
    table = result.table("density_diagnostics")
    if not config.density.enabled:
        if not table.is_empty():
            raise ValueError("Population-average mode cannot claim density diagnostics")
        return
    from riskonomix.density import DENSITIES, DENSITY_AGES

    inputs = load_inputs(str(result.output_dir / "metadata/inputs"))
    retained = histories.select(
        "woman_id",
        "role",
        "replication",
        "entry_age",
        "density",
        pl.col("episodes").list.len().alias("episode_count"),
    ).to_dicts()
    women = {r["woman_id"]: r for r in retained}
    counts = Counter((r["role"], r["replication"]) for r in retained)
    trajectory_counts = Counter(
        (r["role"], r["replication"], band, d)
        for r in retained
        for band, d in enumerate(("unavailable", *r["density"]))
    )
    labels = ("under40", "40-49", "50-64", "65+")
    expected = {
        (role, rep, labels[b], d)
        for role, rep in counts
        for b in range(4)
        for d in (("unavailable",) if b == 0 else DENSITIES)
    }
    keys = ["role", "replication", "age_group", "density"]
    if len(table) != len(expected) or set(table[keys].iter_rows()) != expected:
        raise ValueError("Missing or duplicate density diagnostics")
    for row in table.to_dicts():
        band = labels.index(row["age_group"])
        group = row["role"], row["replication"]
        n = counts[group]
        k = trajectory_counts[*group, band, row["density"]]
        prev = (
            1.0
            if band == 0
            else inputs.density_prevalence[band - 1][DENSITIES.index(row["density"])]
        )
        risk = inputs.density_risk(
            20 if band == 0 else DENSITY_AGES[band - 1],
            None if band == 0 else row["density"],
        )
        if (
            row["retained_women"] != n
            or row["trajectory_count"] != k
            or not np.allclose(
                [
                    row["retained_prevalence"],
                    row["source_prevalence"],
                    row["relative_risk"],
                ],
                [k / n, prev, risk],
            )
        ):
            raise ValueError("Density prevalence/risk diagnostics do not reconcile")
        if row["onsets"] != row["lmp_onsets"] + row["progressive_onsets"]:
            raise ValueError("Density onset types do not reconcile")
        exposure = row["eligible_person_years"]
        rate = row["potential_onset_rate_per_100000"]
        if (exposure == 0 and rate is not None) or (
            exposure > 0
            and (
                rate is None or not np.isclose(rate, row["onsets"] / exposure * 100000)
            )
        ):
            raise ValueError("Density onset exposure does not reconcile")
    if table["onsets"].sum() != sum(r["episode_count"] for r in retained):
        raise ValueError("Density onset count differs from retained potential episodes")
    for event in (
        pl.read_parquet(
            result.output_dir / "tables/clinical_events.parquet",
            columns=[
                "woman_id",
                "event",
                "time",
                "density",
                "exposure_age",
                "relative_risk",
            ],
        )
        .filter(pl.col("event").is_in(["screen", "onset"]))
        .iter_rows(named=True)
    ):
        woman = women[event["woman_id"]]
        age = woman["entry_age"] + event["time"]
        exposure = (
            age - config.disease.cycle_years if event["event"] == "onset" else age
        )
        density = density_at(tuple(woman["density"]), exposure)
        if event["density"] != density:
            raise ValueError(
                "Clinical event density differs from its shared trajectory"
            )
        if event["event"] == "onset" and (
            event["exposure_age"] != exposure
            or not np.isclose(
                event["relative_risk"], inputs.density_risk(exposure, density)
            )
        ):
            raise ValueError("Onset density timing/risk is inconsistent")


def _inspect_event_order(
    result: StudyResults,
    clinical: pl.DataFrame,
    events: pl.DataFrame,
    episode_ids: dict[str, set[int]],
) -> None:
    keys = ["replication", "woman_id", "strategy"]
    logs = pl.read_parquet(
        result.output_dir / "tables/clinical_events.parquet",
        columns=[*keys, "time", "boundary_order", "episode_id", "event", "cause"],
    )
    stops = logs.filter(pl.col("event").is_in(["death", "censoring"]))
    if stops.select(keys).is_duplicated().any() or len(stops) != len(clinical):
        raise ValueError("Clinical branches need exactly one terminal boundary record")
    stop_map = {
        (row["replication"], row["woman_id"], row["strategy"]): row
        for row in stops.iter_rows(named=True)
    }
    for row in clinical.select(*keys, "end_time", "death_cause").iter_rows(named=True):
        stop = stop_map[tuple(row[k] for k in keys)]
        if stop["time"] != row["end_time"] or (stop["event"] == "censoring") != (
            row["death_cause"] == "censored"
        ):
            raise ValueError("Clinical end boundary does not match outcomes")
        if stop["event"] == "death" and stop["cause"] != row["death_cause"]:
            raise ValueError("Clinical cause of death does not match outcomes")
    all_events = pl.concat(
        [
            logs.with_columns(pl.lit("clinical").alias("kind")),
            events.with_columns(pl.lit("resource").alias("kind")),
        ],
        how="diagonal_relaxed",
    )
    if (
        all_events.select(keys + ["time", "boundary_order"]).is_duplicated().any()
        or not all_events["boundary_order"].ge(1).all(ignore_nulls=False)
        or not np.isfinite(all_events["boundary_order"].to_numpy()).all()
        or not all_events["boundary_order"]
        .eq(all_events["boundary_order"].round())
        .all(ignore_nulls=False)
    ):
        raise ValueError("Within-boundary event ordering must be positive and unique")
    for row in all_events.iter_rows(named=True):
        key = tuple(row[k] for k in keys)
        if key not in stop_map:
            raise ValueError("Event lacks a clinical branch")
        stop = stop_map[key]
        if (
            row["time"] < 0
            or row["time"] > stop["time"]
            or row["time"] * 2 != round(row["time"] * 2)
        ):
            raise ValueError("Clinical event outside follow-up or off grid")
        if (
            row["episode_id"] is not None
            and row["episode_id"] not in episode_ids[row["woman_id"]]
        ):
            raise ValueError("Event references an unknown episode")
        if row["time"] != stop["time"]:
            continue
        if row["kind"] == "clinical" and row["event"] in ("death", "censoring"):
            continue
        cancer = stop["event"] == "death" and stop["cause"] == "cancer"
        terminal = row["kind"] == "resource" and row["resource"] == "terminal"
        if not cancer or (
            row["boundary_order"] <= stop["boundary_order"]
            if terminal
            else row["boundary_order"] >= stop["boundary_order"]
        ):
            raise ValueError(
                "Living events must precede breast-cancer death; no actions at other-death or censoring boundaries"
            )


def _inspect_roc(result: StudyResults, config: Settings) -> None:
    """Reconcile saved construction and measurements without sampling or file sources."""
    for model_id in config.models:
        spec = config.model_definition(model_id)
        if not isinstance(spec, ROCDefinition):
            continue
        directory = result.output_dir / "metadata" / "roc" / model_id
        source = load_roc(
            spec, config.prediction.endpoint, (directory / "source.csv").read_bytes()
        )
        metadata = read_json(directory / "metadata.json")
        if (
            metadata["source_sha256"] != source.source_sha256
            or metadata["fingerprint"] != source.fingerprint
        ):
            raise ValueError("ROC source provenance does not reconcile")
        if source.transformation is not None:
            if (directory / "derived.csv").read_text() != curve_csv(
                source.curve
            ) or metadata["transformation"] != {
                **asdict(source.transformation),
                "original_vertices": [
                    list(v) for v in source.transformation.original_vertices
                ],
            }:
                raise ValueError("Hypothetical ROC derivation does not reconcile")
        vertices = (
            result.table("roc_vertices")
            .filter(pl.col("model_id") == model_id)
            .sort("point_index")
        )
        curve = ROCCurve(tuple(vertices.select("fpr", "tpr").iter_rows()))
        if curve != source.curve or not np.allclose(
            vertices["threshold"], curve.boundaries, rtol=0, atol=1e-14
        ):
            raise ValueError("ROC vertices do not reconcile with source")
        intervals = (
            result.table("roc_intervals")
            .filter(pl.col("model_id") == model_id)
            .sort("segment_index")
        )
        if not np.allclose(
            intervals.select(
                "score_lower", "score_upper", "control_mass", "case_mass"
            ).to_numpy(),
            curve.intervals(),
            rtol=0,
            atol=1e-14,
        ):
            raise ValueError("ROC class masses do not reconcile")
        calibration = (
            result.table("calibration")
            .filter(pl.col("model_id") == model_id)
            .row(0, named=True)
        )
        if (
            calibration["preparation_kind"] != "construction"
            or calibration["coefficient"] is not None
            or calibration["target"] is not None
            or calibration["calibration_fingerprint"] != source.fingerprint
            or not np.isclose(calibration["theoretical_auc"], curve.auc)
        ):
            raise ValueError(
                "ROC construction must have theoretical AUC and no fitted coefficient/target"
            )
        predictions = result.table("predictions").filter(pl.col("model_id") == model_id)
        if not predictions["native_score"].is_between(0, 1).all(ignore_nulls=False):
            raise ValueError("Native ROC scores must be within [0,1]")
        independent = predictions.filter(pl.col("role") == "validation")
        cases = independent.filter(pl.col("endpoint_status") == "incident")[
            "native_score"
        ].to_numpy()
        controls = independent.filter(
            pl.col("endpoint_status").is_in(["event_free", "competing_death"])
        )["native_score"].to_numpy()
        points = result.table("roc_operating_points").filter(
            pl.col("model_id") == model_id
        )
        if len(points) != 2 * len(curve.vertices) - 1:
            raise ValueError("ROC diagnostics must include every vertex and midpoint")
        for row in points.to_dicts():
            fpr, tpr = curve.rates(row["threshold"])
            if (
                row["n_cases"] != len(cases)
                or row["n_controls"] != len(controls)
                or not np.allclose(
                    [row["target_fpr"], row["target_tpr"]],
                    [fpr, tpr],
                    rtol=0,
                    atol=1e-14,
                )
            ):
                raise ValueError("ROC operating-point support/targets do not reconcile")
            for scores, field in ((cases, "achieved_tpr"), (controls, "achieved_fpr")):
                if not len(scores):
                    if row[field] is not None:
                        raise ValueError(
                            "ROC rates without class support must be undefined"
                        )
                elif row[field] is None or not np.isclose(
                    row[field], np.mean(scores > row["threshold"]), rtol=0, atol=1e-14
                ):
                    raise ValueError(
                        "ROC achieved rates must use the same synthetic thresholds"
                    )
        validation = (
            result.table("validation")
            .filter(pl.col("model_id") == model_id)
            .row(0, named=True)
        )
        if len(cases) and len(controls):
            endpoints = tuple(
                Endpoint(
                    r["woman_id"], r["endpoint_status"], r["endpoint_time"], r["signal"]
                )
                for r in independent.to_dicts()
            )
            if validation["achieved"] is None or not np.isclose(
                validation["achieved"],
                binary_auc(endpoints, independent["native_original_score"].to_numpy()),
            ):
                raise ValueError("ROC independent AUC does not reconcile")
        elif validation["achieved"] is not None or validation["valid"]:
            raise ValueError(
                "ROC independent AUC without both classes must be undefined"
            )


def _inspect_allocations(result: StudyResults, config: Settings) -> dict[str, object]:
    predictions = result.table("predictions")
    diagnostics = result.table("allocation_diagnostics")
    traces = result.table("allocation_traces")
    allocation = config.prediction.age_density_allocation
    allocated = {
        key
        for key, model in config.models.root
        if allocation.enabled or model.covariate_effects is not None
    }
    if not allocated:
        if not predictions["score"].equals(predictions["original_score"]):
            raise ValueError("Disabled allocation changed original scores")
        if (
            not diagnostics.is_empty()
            or not traces.is_empty()
            or not result.table("allocation_subgroups").is_empty()
        ):
            raise ValueError("Disabled allocation contains allocation diagnostics")
    else:
        expected = len(allocated) * (2 + config.population.replications)
        if (
            len(diagnostics) != expected
            or diagnostics.select("model_id", "role", "replication")
            .is_duplicated()
            .any()
        ):
            raise ValueError(
                "Allocation diagnostics do not cover each model/population"
            )
        for row in diagnostics.to_dicts():
            selected = predictions.filter(
                (pl.col("model_id") == row["model_id"])
                & (pl.col("role") == row["role"])
                & (pl.col("replication") == row["replication"])
            )
            endpoints = tuple(
                Endpoint(
                    r["woman_id"], r["endpoint_status"], r["endpoint_time"], r["signal"]
                )
                for r in selected.to_dicts()
            )
            original, final = (
                selected[c].to_numpy()
                for c in ("native_original_score", "native_score")
            )
            cindex = row["generator"] == "gaussian_cindex"
            eligible = np.asarray(
                [
                    e.status in (CINDEX_ELIGIBLE if cindex else AUC_ELIGIBLE)
                    for e in endpoints
                ],
                dtype=bool,
            )
            if not np.array_equal(eligible, selected["allocation_eligible"].to_numpy()):
                raise ValueError(
                    "Allocation eligibility disagrees with endpoint conventions"
                )
            if not np.array_equal(original[~eligible], final[~eligible]):
                raise ValueError("Allocation changed excluded scores")
            masks = (
                [eligible]
                if cindex
                else [
                    np.asarray([e.status == "incident" for e in endpoints], dtype=bool),
                    np.asarray(
                        [
                            e.status in {"event_free", "competing_death"}
                            for e in endpoints
                        ],
                        dtype=bool,
                    ),
                ]
            )
            if any(
                not np.array_equal(np.sort(original[m]), np.sort(final[m]))
                for m in masks
            ):
                raise ValueError("Allocation changed a required score pool")
            if row["n_total"] != len(selected) or row["n_eligible"] != int(
                eligible.sum()
            ):
                raise ValueError("Allocation population counts do not reconcile")
            for kind, scores in (("original", original), ("final", final)):
                measured = metrics(
                    endpoints, scores, config.prediction.cindex_score_tie_tolerance
                )
                for metric, value in measured.items():
                    saved = row[f"{kind}_{metric}"]
                    if (saved is None) != (value is None) or (
                        value is not None
                        and not np.isclose(saved, value, rtol=0, atol=1e-14)
                    ):
                        raise ValueError("Allocation discrimination does not reconcile")
            if cindex:
                achieved = row["final_cindex"]
                matched = (
                    achieved is not None
                    and abs(achieved - row["target"]) <= allocation.tolerance
                )
                if row["target_matched"] != matched or (row["tuned"] and not matched):
                    raise ValueError("Allocation target attainment does not reconcile")
                if row["role"] == "validation":
                    coefficient = diagnostics.filter(
                        (pl.col("model_id") == row["model_id"])
                        & (pl.col("role") == "calibration")
                    )["coefficient"][0]
                    if row["coefficient"] != coefficient or row["tuned"]:
                        raise ValueError(
                            "Independent allocation validation must keep calibration coefficient"
                        )
                measured_trace = traces.filter(
                    (pl.col("model_id") == row["model_id"])
                    & (pl.col("role") == row["role"])
                    & (pl.col("replication") == row["replication"])
                )
                if len(measured_trace) != row["evaluations"]:
                    raise ValueError("Allocation trace count does not reconcile")
                if not measured_trace.is_empty():
                    best = min(
                        measured_trace.to_dicts(),
                        key=lambda r: (
                            abs(r["achieved"] - row["target"]),
                            r["coefficient"],
                        ),
                    )
                    if (
                        best["coefficient"] != row["coefficient"]
                        or best["achieved"] != achieved
                    ):
                        raise ValueError(
                            "Allocation did not retain the closest measured candidate"
                        )
    # Expand model scores onto their explicitly selected policies, without redrawing.
    clinical = result.table("clinical_outcomes").filter(
        pl.col("strategy").is_in(
            [s for s in config.strategies if config.strategy_model(s) is not None]
        )
    )
    copies = [
        predictions.filter(
            (pl.col("role") == "evaluation")
            & (pl.col("model_id") == config.strategy_model(s))
        ).select(
            "woman_id",
            pl.lit(s).alias("strategy"),
            pl.col("score").alias("saved_score"),
        )
        for s in config.strategies
        if config.strategy_model(s) is not None
    ]
    saved_scores = (
        pl.concat(copies)
        if copies
        else pl.DataFrame(
            schema={
                "woman_id": pl.String,
                "strategy": pl.String,
                "saved_score": pl.Float64,
            }
        )
    )
    paired = clinical.join(
        saved_scores, on=["woman_id", "strategy"], how="left", validate="1:1"
    )
    if paired["saved_score"].null_count() or not paired["score"].equals(
        paired["saved_score"]
    ):
        raise ValueError("Clinical branches do not use saved final scores")
    return {"enabled": bool(allocated), "populations": len(diagnostics)}


def _inspect_new_constructions(
    result: StudyResults, config: Settings
) -> dict[str, dict]:
    """Reconcile deterministic construction metadata from portable input snapshots."""
    models = {
        row["model_id"]: row["state"]
        for row in read_json(result.output_dir / "metadata/models.json")
    }
    laws: dict[str, AUCLaw] = {}
    calibration = result.table("calibration")
    validation = result.table("validation")
    for model_id in config.models:
        definition = config.model_definition(model_id)
        if isinstance(definition, EmpiricalDefinition):
            directory = result.output_dir / "metadata" / "empirical" / model_id
            source = load_empirical(definition, (directory / "source.csv").read_bytes())
            if read_json(directory / "metadata.json") != empirical_input_metadata(
                source, definition
            ):
                raise ValueError("Empirical input metadata does not reconcile")
            state = empirical_construction_from_dict(models[model_id])
            if (
                state.covariates != source.covariates
                or state.age_bandwidth_years != definition.age_bandwidth_years
                or state.cases != source.cases
                or state.controls != source.controls
                or state.input_fingerprint != source.fingerprint
                or state.theoretical_auc != source.theoretical_auc
            ):
                raise ValueError("Empirical construction does not match input snapshot")
            if state.covariates:
                from riskonomix.empirical import conditional_rates, sampling_support

                expected_support = []
                selected_predictions = result.table("predictions").filter(
                    pl.col("model_id") == model_id
                )
                for (role, replication), group in selected_predictions.group_by(
                    "role", "replication"
                ):
                    endpoints = tuple(
                        Endpoint(
                            r["woman_id"],
                            r["endpoint_status"],
                            r["endpoint_time"],
                            r["signal"],
                        )
                        for r in group.to_dicts()
                    )
                    expected_support.extend(
                        dict(r, model_id=model_id, role=role, replication=replication)
                        for r in sampling_support(
                            state,
                            endpoints,
                            group["scoring_age"],
                            group["scoring_density"],
                        )
                    )
                saved_support = result.table("sampling_support").filter(
                    pl.col("model_id") == model_id
                )
                expected_frame = records_frame("sampling_support", expected_support)
                columns = ["role", "replication", "outcome", "age", "density"]
                assert_frame_equal(
                    saved_support.sort(columns),
                    expected_frame.select(saved_support.columns).sort(columns),
                )
                for audit in (
                    result.table("cutoff_audit")
                    .filter(
                        (pl.col("model_id") == model_id)
                        & (pl.col("scenario_id") == "baseline")
                    )
                    .to_dicts()
                ):
                    rates = conditional_rates(
                        state,
                        audit["cutoff"],
                        selected_predictions.filter(pl.col("role") == audit["role"]),
                    )
                    for observed, expected_rate in zip(
                        (audit["expected_fpr"], audit["expected_tpr"]),
                        rates,
                        strict=True,
                    ):
                        if (observed is None) != (expected_rate is None) or (
                            observed is not None
                            and not np.isclose(
                                observed, expected_rate, atol=1e-14, rtol=0
                            )
                        ):
                            raise ValueError(
                                "Conditional empirical cutoff probabilities do not reconcile"
                            )
            theoretical = source.theoretical_auc
            expected_coefficient = None
            rows = result.table("predictions").filter(pl.col("model_id") == model_id)
            for statuses, support in (
                (["incident"], source.cases),
                (["event_free", "competing_death"], source.controls),
                (["occult", "incomplete", "resolved"], source.cases + source.controls),
            ):
                selected = rows.filter(pl.col("endpoint_status").is_in(statuses))
                if not np.isin(
                    selected["native_original_score"].to_numpy(),
                    [score for score, _ in support],
                ).all():
                    raise ValueError(
                        "Empirical scores contain values outside observed class support"
                    )
        elif isinstance(definition, AUCDefinition):
            state = models[model_id]
            expected_coefficient = None
            if definition.roc_family.kind == "binormal_equal":
                expected_coefficient = (
                    float(
                        np.sqrt(2)
                        * config.prediction.noise_sd
                        * ndtri(definition.target)
                    )
                    if definition.construction == "analytic"
                    else state["coefficient"]
                )
            if state["coefficient"] != expected_coefficient:
                raise ValueError("AUC construction coefficient does not reconcile")
            law = construct_law(
                definition,
                config.prediction.auc_defaults,
                config.prediction.noise_sd,
                expected_coefficient,
            )
            if AUCLaw.from_dict(state["law"]) != law:
                raise ValueError("Saved AUC family parameters do not reconcile")
            theoretical = law.theoretical_auc
            laws[model_id] = law
        else:
            continue
        row = calibration.filter(pl.col("model_id") == model_id).row(0, named=True)
        kind = (
            "fitting"
            if isinstance(definition, AUCDefinition)
            and definition.construction == "fit"
            else "construction"
        )
        if (
            row["preparation_kind"] != kind
            or row["theoretical_auc"] != theoretical
            or row["coefficient"] != expected_coefficient
            or not row["success"]
        ):
            raise ValueError("Prediction construction record does not reconcile")
        row = validation.filter(pl.col("model_id") == model_id).row(0, named=True)
        if row["theoretical_auc"] != theoretical:
            raise ValueError("Independent validation has the wrong theoretical AUC")
        predictions = result.table("predictions").filter(
            (pl.col("model_id") == model_id) & (pl.col("role") == "validation")
        )
        statuses = predictions["endpoint_status"].to_list()
        if model_id in laws:
            checks = family_diagnostics(
                model_id,
                laws[model_id],
                statuses,
                predictions["native_original_score"].to_numpy(),
                config.prediction.noise_mean,
                config.prediction.noise_sd,
            )
            for table, field in (
                ("auc_operating_points", "operating_points"),
                ("roc_empirical", "empirical"),
            ):
                saved = (
                    result.table(table)
                    .filter(pl.col("model_id") == model_id)
                    .sort("point_index")
                )
                assert_frame_equal(
                    saved, records_frame(table, checks[field]).select(saved.columns)
                )
        endpoints = tuple(
            Endpoint(str(i), status, float(time), float(signal))
            for i, (status, time, signal) in enumerate(
                zip(
                    statuses,
                    predictions["endpoint_time"],
                    predictions["signal"],
                    strict=True,
                )
            )
        )
        eligible = [e.status for e in endpoints if e.status in AUC_ELIGIBLE]
        supported = "incident" in eligible and any(
            status != "incident" for status in eligible
        )
        achieved = (
            binary_auc(endpoints, predictions["native_original_score"].to_numpy())
            if supported
            else None
        )
        if achieved is None:
            if row["achieved"] is not None or row["valid"]:
                raise ValueError("Undefined prediction AUC must remain unavailable")
        elif not row["valid"] or not np.isclose(
            achieved, row["achieved"], rtol=0, atol=1e-13
        ):
            raise ValueError("Independent prediction AUC does not reconcile")
    return {
        model_id: {**asdict(law), "parameters": dict(law.parameters)}
        for model_id, law in laws.items()
    }


def _inspect_score_scales(result: StudyResults, config: Settings) -> None:
    models = {
        row["model_id"]: row
        for row in read_json(result.output_dir / "metadata/models.json")
    }
    metadata = {
        row["model_id"]: row
        for row in read_json(result.output_dir / "metadata/score_scales.json")
    }
    if set(models) != set(metadata) or set(models) != set(config.models):
        raise ValueError("Score-scale model coverage does not reconcile")
    expected_rows = []
    expected_operating = []
    for key, model in models.items():
        definition = config.model_definition(key)
        curve = None
        mean = config.prediction.noise_mean
        if isinstance(definition, ROCDefinition):
            vertices = (
                result.table("roc_vertices")
                .filter(pl.col("model_id") == key)
                .sort("point_index")
            )
            curve = ROCCurve(tuple(vertices.select("fpr", "tpr").iter_rows()))
        elif isinstance(definition, AUCDefinition):
            mean -= model["state"]["law"]["reference_separation"] / 2
        mapping = ScoreTransform(
            key,
            definition.score_scale,
            mean,
            config.prediction.noise_sd,
            curve,
            empirical=empirical_construction_from_dict(model["state"])
            if isinstance(definition, EmpiricalDefinition)
            else None,
        )
        if metadata[key] != mapping.metadata(config.screening):
            raise ValueError("Score-scale metadata does not reconcile")
        if curve is not None:
            expected_operating.extend(
                mapping.operating_points(
                    result.table("roc_operating_points")
                    .filter(pl.col("model_id") == key)
                    .to_dicts()
                )
            )
        rows = result.table("predictions").filter(pl.col("model_id") == key)
        calibration = rows.filter(pl.col("role") == "calibration")[
            "native_original_score"
        ].to_numpy()
        cutoffs = resolve_cutoffs(config.screening, mapping, calibration)
        bounds = cutoffs.native
        shown = mapping.apply(
            np.concatenate(
                (
                    rows["native_original_score"].to_numpy(),
                    rows["native_score"].to_numpy(),
                    bounds or (),
                )
            )
        )
        n = len(rows)
        if not np.array_equal(shown[:n], rows["original_score"]) or not np.array_equal(
            shown[n : 2 * n], rows["score"]
        ):
            raise ValueError("Saved score transformation does not reconcile")
        expected_native = list(bounds) if bounds is not None else None
        if (
            expected_native != model["native_thresholds"]
            or list(cutoffs.selected) != model["thresholds"]
        ):
            raise ValueError("Frozen transformed cutoffs do not reconcile")
        for j, name in enumerate(("lower", "upper")):
            native_column = rows[f"native_threshold_{name}"]
            native_matches = (
                native_column.is_null().all()
                if bounds is None
                else native_column.is_not_null().all()
                and (native_column == bounds[j]).all()
            )
            selected_column = rows[f"threshold_{name}"]
            if (
                not native_matches
                or not selected_column.is_not_null().all()
                or not (selected_column == cutoffs.selected[j]).all()
            ):
                raise ValueError("Per-woman cutoff records do not reconcile")
        for strategy in config.strategies:
            if config.strategy_model(strategy) != key:
                continue
            policy = config.strategy_policy(strategy)
            policy_cutoffs = resolve_cutoffs(policy, mapping, calibration)
            outcomes = result.table("clinical_outcomes").filter(
                pl.col("strategy") == strategy
            )
            clinical_scores = outcomes["score"].to_numpy()
            intervals = policy.intervals_years
            expected_intervals = np.where(
                clinical_scores < policy_cutoffs.selected[0],
                intervals[0],
                np.where(
                    clinical_scores < policy_cutoffs.selected[1],
                    intervals[1],
                    intervals[2],
                ),
            )
            if not np.array_equal(
                expected_intervals, outcomes["interval_years"].to_numpy()
            ):
                raise ValueError(
                    "Screening intervals do not reconcile with final-score cutoffs"
                )
        validation = rows.filter(pl.col("role") == "validation")
        expected_rows.extend(
            distribution_rows(
                key,
                mapping,
                validation["endpoint_status"].to_list(),
                validation["original_score"].to_numpy(),
                validation["score"].to_numpy(),
                config.presentation.score_distribution_bins,
            )
        )
    expected = records_frame("score_distributions", expected_rows)
    operating_order = ["model_id", "point_kind", "point_index"]
    assert_frame_equal(
        records_frame("score_scale_operating_points", expected_operating).sort(
            operating_order
        ),
        result.table("score_scale_operating_points").sort(operating_order),
        check_column_order=False,
        check_exact=True,
    )
    columns = ["model_id", "score_kind", "group", "bin_index"]
    assert_frame_equal(
        expected.sort(columns),
        result.table("score_distributions").sort(columns),
        check_column_order=False,
        check_exact=True,
    )


def _inspect_sensitivity(result: StudyResults) -> None:
    path = result.output_dir / "metadata/sensitivity_catalog.json"
    if not path.exists():
        return
    catalog = read_json(path)
    if len({row["scenario_id"] for row in catalog}) != len(catalog):
        raise ValueError("Duplicate sensitivity scenario labels")
    outcomes = result.table("sensitivity")
    nmb = result.table("sensitivity_nmb")
    completed = {}
    for row in catalog:
        if row["status"] == "unavailable":
            if not row["reason"] or row["bundle"] is not None:
                raise ValueError(
                    "Unavailable scenario must retain a reason without a child bundle"
                )
            continue
        if row["status"] != "complete":
            continue  # Failed scenarios may retain only partial numerical stages.
        relative = Path(row["bundle"])
        root = (result.output_dir / relative).resolve()
        if relative.is_absolute() or not root.is_relative_to(result.output_dir):
            raise ValueError("Sensitivity child link escapes the portable bundle")
        if row["run_id"] in completed and completed[row["run_id"]] != root:
            raise ValueError("Identical sensitivity scenarios must reuse one bundle")
        completed[row["run_id"]] = root
        child = result if root == result.output_dir else StudyResults.load(root)
        if row["run_id"] == "baseline" and root != result.output_dir:
            raise ValueError("Sensitivity baseline must reuse the parent")
        if root != result.output_dir:
            config = read_json(root / "metadata/config.json")
            if "sensitivity" in config["analyses"]:
                raise ValueError("Sensitivity children cannot recurse")
        for saved, original, columns in (
            (outcomes, child.summary(), ["strategy", "cost", "qaly", "life_years"]),
            (nmb, child.table("nmb"), ["strategy", "wtp", "nmb", "incremental_nmb"]),
        ):
            if row["scenario_id"] == "baseline" and saved is outcomes:
                continue
            actual = saved.filter(pl.col("scenario_id") == row["scenario_id"]).select(
                columns
            )
            assert_frame_equal(
                actual.sort(columns[:2]),
                original.select(columns).sort(columns[:2]),
                check_exact=True,
            )


def inspect_bundle(path: str | Path) -> dict[str, object]:
    """Verify integrity and reconcile retained women, ledgers, costs, and fits.

    Raise on missing or inconsistent results. Presentation and optional analysis
    tables are not required. No artifacts are written and no randomness is drawn.
    """
    result = StudyResults.load(path)
    config = Settings.model_validate(
        read_json(result.output_dir / "metadata" / "config.json")
    )
    if config.execution.artifacts == "standard":
        return inspect_compact(result, config)
    p = config.population
    histories = result.histories()
    if histories["woman_id"].is_duplicated().any():
        raise ValueError("Retained woman IDs are not unique")
    if dict(histories.group_by("role").len().iter_rows()) != {
        "calibration": p.calibration_n,
        "validation": p.validation_n,
        "evaluation": p.cohort_n * p.replications,
    }:
        raise ValueError("Retained population counts do not match configuration")
    episode_ids = _inspect_episodes(histories, config)
    clinical = result.table("clinical_outcomes")
    _inspect_density(result, config, histories)
    if len(clinical) != p.cohort_n * p.replications * len(config.strategies):
        raise ValueError("Clinical branch count does not match configuration")
    keys = ["replication", "woman_id", "strategy"]
    if clinical.select(keys).is_duplicated().any():
        raise ValueError("Clinical branches have duplicate patient/strategy keys")
    evaluation = histories.filter(pl.col("role") == "evaluation")
    if (
        set(clinical["strategy"]) != set(config.strategies)
        or not clinical.group_by("woman_id")
        .agg(pl.col("strategy").n_unique())["strategy"]
        .eq(len(config.strategies))
        .all(ignore_nulls=False)
        or set(zip(clinical["replication"], clinical["woman_id"], strict=True))
        != set(zip(evaluation["replication"], evaluation["woman_id"], strict=True))
    ):
        raise ValueError(
            "Clinical branches do not pair every evaluation woman/strategy"
        )
    if not (
        clinical.select(
            pl.sum_horizontal(
                "true_positive", "false_positive", "true_negative", "false_negative"
            )
        )
        .to_series()
        .eq(clinical["screens"])
        .all(ignore_nulls=False)
    ):
        raise ValueError("Screen results do not reconcile with screen counts")
    health = pl.read_parquet(
        result.output_dir / "tables/health_intervals.parquet", columns=[*keys, "end"]
    ).join(
        clinical[keys + ["end_time"]],
        on=keys,
        how="left",
        validate="m:1",
        maintain_order="left",
    )
    if not health["end"].le(health["end_time"]).all(ignore_nulls=False):
        raise ValueError("Health intervals exceed follow-up or lack a clinical branch")
    del health
    events = pl.read_parquet(
        result.output_dir / "tables/resource_events.parquet",
        columns=[*keys, "time", "boundary_order", "episode_id", "resource"],
    ).join(
        clinical[keys + ["end_time"]],
        on=keys,
        how="left",
        validate="m:1",
        maintain_order="left",
    )
    if not events["time"].le(events["end_time"]).all(ignore_nulls=False):
        raise ValueError("Resource events exceed follow-up or lack a clinical branch")
    _inspect_event_order(result, clinical, events, episode_ids)
    del events
    patients = result.table("patient_outcomes")
    for total, suffix in (("cost", ""), ("cost_undiscounted", "_undiscounted")):
        categories = [
            name
            for name in patients.columns
            if name.startswith("cost_")
            and name != "cost_undiscounted"
            and name.endswith("_undiscounted") == bool(suffix)
        ]
        if not np.allclose(
            patients.select(pl.sum_horizontal(categories)).to_series(),
            patients[total],
            rtol=1e-7,
            atol=0,
        ):
            raise ValueError(f"Patient cost categories do not reconcile with {total}")
    calibration = result.table("calibration")
    if not calibration.is_empty():
        if not calibration["success"].all(ignore_nulls=False):
            raise ValueError("Calibration includes unsuccessful fits")
        fitted = calibration.filter(pl.col("preparation_kind") == "fitting")
        if not (
            (fitted["achieved"] - fitted["target"])
            .abs()
            .le(config.prediction.fit_tolerance)
            .all(ignore_nulls=False)
        ):
            raise ValueError("Calibration targets exceed configured fit tolerance")
    _inspect_roc(result, config)
    auc_families = _inspect_new_constructions(result, config)
    _inspect_sensitivity(result)
    _inspect_score_scales(result, config)
    allocation = _inspect_allocations(result, config)
    clinical_calibration = _inspect_clinical_calibration(result, config)
    detection_calibration = _inspect_detection(result, config)
    directory = str(result.output_dir / "metadata" / "inputs")
    load_inputs(
        directory
    )  # Validate the saved tables, never the original filesystem location.
    provenance = read_json(result.output_dir / "metadata" / "provenance.json")
    if input_hashes(directory) != provenance["input_hashes"]:
        raise ValueError("Saved input hashes disagree with provenance")
    clinical_totals = (
        clinical.group_by("strategy")
        .agg(
            pl.col("screens", "true_positive", "false_positive", "false_negative").sum()
            / p.replications
        )
        .sort("strategy")
    )
    return {
        "bundle": str(result.output_dir),
        "checks": "passed",
        **({"auc_families": auc_families} if auc_families else {}),
        "allocation": allocation,
        "retained_women": len(histories),
        "evaluation_branches": len(clinical),
        "clinical_calibration": clinical_calibration,
        "detection_calibration": detection_calibration,
        "average_cohort_screen_results": {
            row["strategy"]: {
                key: value for key, value in row.items() if key != "strategy"
            }
            for row in clinical_totals.iter_rows(named=True)
        },
        "calibration": calibration[
            [
                "model_id",
                "preparation_kind",
                "coefficient",
                "target",
                "theoretical_auc",
                "achieved",
            ]
        ].to_dicts()
        if not calibration.is_empty()
        else [],
        "summary": result.summary()
        .select("strategy", "cost", "qaly", "life_years")
        .to_dicts(),
    }


def inspect_compact(result: StudyResults, config: Settings) -> dict[str, object]:
    """Verify only the compact contract; never claim to audit unretained ledgers."""
    from polars.testing import assert_frame_equal

    from riskonomix.economics import analyze_replications, calculate_ceac, ceac_wtp_grid
    from riskonomix.persistence import DETAILED_TABLES

    if any(
        (result.output_dir / "tables" / f"{name}.parquet").exists()
        for name in DETAILED_TABLES
    ):
        raise ValueError("Standard bundle unexpectedly contains individual artifacts")
    replication = result.table("replication_outcomes")
    if len(replication) != config.population.replications * len(config.strategies):
        raise ValueError("Replication count does not match configuration")
    if not replication["cohort_size"].eq(config.population.cohort_n).all():
        raise ValueError("Replication population does not match configuration")
    expected = analyze_replications(
        replication,
        result.table("economic_totals"),
        config.reference,
        config.economics.willingness_to_pay,
        config.economics.confidence_level,
    )
    for name, frame in expected.items():
        keys = [
            key for key in ("strategy", "replication", "wtp") if key in frame.columns
        ]
        assert_frame_equal(
            result.table(name).select(frame.columns).sort(keys),
            frame.sort(keys),
            check_exact=False,
            rel_tol=1e-12,
            abs_tol=1e-12,
        )
    if (
        "valuation_psa" in config.analyses
        and result.statuses().get("valuation_psa", {}).get("status") == "complete"
    ):
        expected_ceac = calculate_ceac(
            result.table("psa_strategy_outcomes"),
            ceac_wtp_grid(config.economics.willingness_to_pay, config.psa.ceac_points),
        )
        assert_frame_equal(
            result.table("ceac").select(expected_ceac.columns).sort("strategy", "wtp"),
            expected_ceac.sort("strategy", "wtp"),
        )
    clinical = result.table("clinical_summary")
    if set(clinical["strategy"]) != set(config.strategies):
        raise ValueError("Clinical summary strategies differ from configuration")
    if not np.allclose(
        clinical["screens"],
        clinical.select(
            pl.sum_horizontal(
                "true_positive", "false_positive", "true_negative", "false_negative"
            )
        ).to_series(),
    ):
        raise ValueError("Clinical screen counts do not reconcile")
    directory = str(result.output_dir / "metadata/inputs")
    load_inputs(directory)
    provenance = read_json(result.output_dir / "metadata/provenance.json")
    if input_hashes(directory) != provenance["input_hashes"]:
        raise ValueError("Saved inputs disagree with provenance")
    return {
        "checks": "passed",
        "retention": "standard",
        "evaluation_women": config.population.cohort_n * config.population.replications,
        "strategies": list(config.strategies),
        "verified": [
            "artifact hashes",
            "input snapshots",
            "paired replication aggregates",
            "economic comparisons",
            "saved price CEACs",
            "clinical screen counts",
        ],
        "unavailable": "Individual histories and ledgers were not retained; individual-level audit requires Detailed mode.",
    }
