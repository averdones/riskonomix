"""Public orchestration: preparation, paired branches, valuation, and durable stages."""

from __future__ import annotations

import json
import time
from collections import Counter
from collections.abc import Iterator, Mapping
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, cast

import numpy as np
import polars as pl
from scipy.special import ndtri

from riskonomix import _progress as progress
from riskonomix.allocation import allocate_scores
from riskonomix.allocation_diagnostics import diagnostic_rows
from riskonomix.auc import AUCLaw
from riskonomix.clinical import (
    History,
    endpoint_for,
    prepare_candidate,
    simulate_branch,
)
from riskonomix.config import (
    AUCDefinition,
    EmpiricalDefinition,
    ROCDefinition,
    Screening,
    Settings,
    expand_overrides,
    load_settings,
    merge_checked,
)
from riskonomix.density import density_at, density_diagnostics
from riskonomix.detection import DetectionModel, fit_detection
from riskonomix.economics import (
    ValuationSettings,
    analyze_outcomes,
    run_valuation_psa,
    value_ledgers,
)
from riskonomix.empirical import (
    EmpiricalConstruction,
    EmpiricalGenerator,
    load_empirical,
)
from riskonomix.empirical import calibration_record as empirical_calibration_record
from riskonomix.empirical import (
    construction_from_dict as empirical_construction_from_dict,
)
from riskonomix.hooks import Analysis, Renderer
from riskonomix.inputs import InputData, load_inputs
from riskonomix.persistence import (
    cache_read,
    cache_tables,
    cache_write,
    cached_tables,
    digest,
    enclosing_bundles,
    fingerprints,
    model_fingerprint,
    new_bundle,
    read_json,
    refresh_manifest,
    retains_table,
    save_inputs,
    save_table,
    stage_status,
    verify_bundle,
    write_json,
)
from riskonomix.prediction import (
    AUC_ELIGIBLE,
    CINDEX_ELIGIBLE,
    FamilyAUCGenerator,
    FitResult,
    GaussianAUCGenerator,
    GaussianCIndexGenerator,
    PreparedFit,
    family_diagnostics,
    validate_scores,
)
from riskonomix.preparation import prediction_preparation
from riskonomix.publication import experiment_lock, publish_bundle
from riskonomix.randomness import rng_for, seed_for
from riskonomix.roc import (
    ROCConstruction,
    ROCCurveGenerator,
    calibration_record,
    construction_from_dict,
    load_roc,
)
from riskonomix.roc import (
    diagnostics as roc_diagnostics,
)
from riskonomix.score_scale import distribution_rows, resolve_cutoffs, transform_for
from riskonomix.sensitivity import announce_scenarios, expand_scenarios
from riskonomix.tables import TABLE_SCHEMAS, records_frame
from riskonomix.treatment import CureModel, fit_cures, validate_coverage


class StageError(RuntimeError):
    def __init__(self, message: str, output_dir: Path):
        super().__init__(f"{message}. Saved partial bundle: {output_dir}")
        self.output_dir = output_dir


def generator_for(
    settings: Settings, model_id: str
) -> (
    GaussianCIndexGenerator
    | FamilyAUCGenerator
    | GaussianAUCGenerator
    | ROCCurveGenerator
    | EmpiricalGenerator
):
    spec, p = settings.model_definition(model_id), settings.prediction
    if isinstance(spec, EmpiricalDefinition):
        return EmpiricalGenerator(
            model_id=model_id,
            age_bandwidth_years=spec.age_bandwidth_years,
            bootstrap_samples=p.bootstrap_samples,
            confidence=p.confidence_level,
            tie_tolerance=p.cindex_score_tie_tolerance,
        )
    if isinstance(spec, ROCDefinition):
        return ROCCurveGenerator(
            model_id=model_id,
            bootstrap_samples=p.bootstrap_samples,
            confidence=p.confidence_level,
            tie_tolerance=p.cindex_score_tie_tolerance,
        )
    kwargs: dict[str, Any] = {
        "model_id": model_id,
        "target": spec.target,
        "noise_mean": p.noise_mean,
        "noise_sd": p.noise_sd,
        "lower": p.coefficient_lower,
        "upper": p.coefficient_upper,
        "tolerance": p.fit_tolerance,
        "max_iterations": p.max_iterations,
        "width_tolerance": p.coefficient_width_tolerance,
        "bootstrap_samples": p.bootstrap_samples,
        "confidence": p.confidence_level,
    }
    if spec.generator == "gaussian_cindex":
        return GaussianCIndexGenerator(
            **kwargs, tie_tolerance=p.cindex_score_tie_tolerance
        )
    assert isinstance(spec, AUCDefinition)
    if spec.generator == "parametric_auc":
        return FamilyAUCGenerator(
            model_id,
            spec,
            p.auc_defaults,
            p.noise_mean,
            p.noise_sd,
            p.bootstrap_samples,
            p.confidence_level,
        )
    return GaussianAUCGenerator(
        **kwargs,
        construction=spec.construction,
        specification=spec,
        defaults=p.auc_defaults,
    )


def residual_percentiles(
    histories: tuple[History, ...], settings: Settings, model_id: str
) -> np.ndarray:
    group = settings.models[model_id].residual_draw_group
    if group is None:
        raise ValueError("Shared residual draws require a group")
    return np.asarray(
        [
            (
                int(
                    rng_for(
                        settings.execution.seed,
                        h.role,
                        h.replication,
                        h.candidate,
                        "covariate_residual_v1",
                        group,
                        0,
                    ).integers(0, 1 << 52)
                )
                + 0.5
            )
            / (1 << 52)
            for h in histories
        ]
    )


def empirical_covariates(histories: tuple[History, ...]) -> dict[str, Any]:
    return {
        "ages": [h.entry_age for h in histories],
        "densities": [density_at(h.density, h.entry_age) for h in histories],
    }


def noise_for(
    histories: tuple[History, ...], settings: Settings, model_id: str
) -> np.ndarray:
    spec, p = settings.models[model_id], settings.prediction
    if (
        isinstance(spec.definition, EmpiricalDefinition)
        and spec.definition.sampling == "age_density"
    ):
        return residual_percentiles(histories, settings, model_id)
    values = []
    for h in histories:
        status = endpoint_for(h, settings).status
        mean = (
            getattr(p, f"{status}_noise_mean")
            if status == "incomplete"
            else p.noise_mean
        )
        sd = getattr(p, f"{status}_noise_sd") if status == "incomplete" else p.noise_sd
        if spec.draw_group is not None:
            # Center 52-bit bins to keep every coupled normal quantile finite.
            u = (
                int(
                    rng_for(
                        settings.execution.seed,
                        h.role,
                        h.replication,
                        h.candidate,
                        "covariate_score_pool_v1"
                        if spec.residual_draw_group
                        else "prediction_coupling_v1",
                        spec.draw_group,
                        0,
                    ).integers(0, 1 << 52)
                )
                + 0.5
            ) / (1 << 52)
            values.append(
                mean + sd * float(ndtri(u))
                if spec.definition.generator
                in {"gaussian_auc", "parametric_auc", "gaussian_cindex"}
                else u
            )
            continue
        if isinstance(
            settings.model_definition(model_id), (ROCDefinition, EmpiricalDefinition)
        ):
            values.append(
                float(
                    rng_for(
                        settings.execution.seed,
                        h.role,
                        h.replication,
                        h.candidate,
                        "prediction",
                        spec.noise_identity,
                        0,
                    ).random()
                )
            )
            continue
        values.append(
            float(
                rng_for(
                    settings.execution.seed,
                    h.role,
                    h.replication,
                    h.candidate,
                    "prediction",
                    spec.noise_identity,
                    0,
                ).normal(mean, sd)
            )
        )
    return np.asarray(values)


@dataclass(frozen=True)
class ChunkResult:
    data: Any
    reused: bool


def _prepare_chunk(
    args: tuple[Settings, str, int, int, int, str],
) -> ChunkResult:
    settings, role, replication, start, end, stage_key = args
    key = digest([stage_key, role, replication, start, end])
    e = settings.execution
    cached = cache_read(e.cache_root, "history_chunks", key, e.use_cache)
    if cached is not None:
        return ChunkResult(cached, True)
    inputs = load_inputs(settings.inputs.directory)
    records = [
        prepare_candidate(settings, role, replication, i, inputs).to_dict()
        for i in range(start, end)
    ]
    cache_write(e.cache_root, "history_chunks", key, records, e.use_cache)
    return ChunkResult(records, False)


def _map_chunks(
    function: Any,
    tasks: list[Any],
    settings: Settings,
) -> Iterator[ChunkResult]:
    if settings.execution.workers == 1:
        for item in tasks:
            yield function(item)
        return
    # Consume in submission order, preserving scientific record and aggregation order.
    with ProcessPoolExecutor(max_workers=settings.execution.workers) as executor:
        # Bound completed results waiting behind an earlier batch. A clinical
        # batch contains Python records for every selected strategy, so eager
        # submission can otherwise retain many large results simultaneously.
        yield from executor.map(
            function, tasks, buffersize=settings.execution.workers * 2
        )


def prepare_histories(settings: Settings) -> tuple[tuple[History, ...], dict[str, Any]]:
    histories: list[History] = []
    diagnostics: dict[str, Any] = {}
    p, e = settings.population, settings.execution
    key = fingerprints(settings)["histories"]
    plan = prediction_preparation(settings)
    roles = [
        (role, 0, n) for role, n in plan.counts().items() if role != "evaluation" and n
    ]
    roles += [("evaluation", rep, p.cohort_n) for rep in range(p.replications)]
    progress.stage("Prepare study populations")
    for role, rep, n in roles:
        progress.start_step(f"population_{role}")
        label = {
            "calibration": "Prepare prediction calibration women",
            "validation": "Prepare prediction validation women",
            "evaluation": f"Prepare evaluation women · replication {rep + 1}/{p.replications}",
        }[role]
        accepted: list[History] = []
        cursor, rejected, round_number, reused, batches = 0, 0, 0, 0, 0
        with progress.task(label, n, "eligible women") as active:
            while len(accepted) < n:
                need = n - len(accepted)
                end = cursor + need
                phase = (
                    "Initial candidates"
                    if round_number == 0
                    else f"Replacement round {round_number}"
                )
                if round_number:
                    progress.notice(
                        f"  {label}: {phase.lower()} · {need:,} additional eligible women needed"
                    )
                active.update(
                    detail=f"{phase} · {need:,} eligible women needed · {cursor:,} candidates examined · {rejected:,} excluded"
                )
                if end > n * p.max_candidate_multiplier:
                    raise ValueError(
                        "Eligibility sampling exhausted configured candidate limit"
                    )
                tasks = [
                    (settings, role, rep, start, min(start + e.chunk_size, end), key)
                    for start in range(cursor, end, e.chunk_size)
                ]
                examined = cursor
                for chunk in _map_chunks(_prepare_chunk, tasks, settings):
                    before = len(accepted)
                    batches += 1
                    reused += int(chunk.reused)
                    for record in chunk.data:
                        history = History.from_dict(record)
                        if history.eligible:
                            accepted.append(history)
                        else:
                            rejected += 1
                    examined += len(chunk.data)
                    active.update(
                        len(accepted) - before,
                        detail=(
                            f"{phase} · {n - len(accepted):,} eligible women needed · "
                            f"{examined:,} candidates examined · {rejected:,} excluded · {reused:,}/{batches:,} batches reused"
                        ),
                    )
                cursor = end
                round_number += 1
            active.update(
                detail=(
                    f"{cursor:,} candidates · {rejected:,} excluded · "
                    f"{round_number - 1} replacement rounds · {reused:,}/{batches:,} batches reused"
                )
            )
        histories.extend(accepted)
        diagnostics[f"{role}:{rep}"] = {
            "retained": n,
            "candidates": cursor,
            "excluded_before_entry": rejected,
        }
    return tuple(histories), diagnostics


@dataclass(frozen=True)
class PreparedModel:
    model_id: str
    state: PreparedFit | ROCConstruction | EmpiricalConstruction
    thresholds: tuple[float, float]
    native_thresholds: tuple[float, float] | None


@dataclass(frozen=True)
class PreparedStrategy:
    strategy_id: str
    model_id: str | None
    screening: Screening
    thresholds: tuple[float, float] | None
    native_thresholds: tuple[float, float] | None


def prepare_strategies(
    settings: Settings, models: tuple[PreparedModel, ...], predictions: pl.DataFrame
) -> tuple[PreparedStrategy, ...]:
    """Resolve policy cutoffs from the same retained model calibration scores."""
    if models:
        progress.start_step("cutoffs")
    by_id = {m.model_id: m for m in models}
    prepared = []
    for strategy in settings.strategies:
        model_id, policy = (
            settings.strategy_model(strategy),
            settings.strategy_policy(strategy),
        )
        if model_id is None:
            prepared.append(PreparedStrategy(strategy, None, policy, None, None))
            continue
        model = by_id[model_id]
        calibration = predictions.filter(
            (pl.col("model_id") == model_id) & (pl.col("role") == "calibration")
        )
        cutoffs = resolve_cutoffs(
            policy,
            transform_for(settings, model_id, model.state),
            calibration["native_original_score"].to_numpy(),
        )
        prepared.append(
            PreparedStrategy(
                strategy, model_id, policy, cutoffs.selected, cutoffs.native
            )
        )
    return tuple(prepared)


def _prepared_model(
    settings: Settings,
    model_id: str,
    state: PreparedFit | ROCConstruction | EmpiricalConstruction,
    calibration_scores: np.ndarray,
) -> PreparedModel:
    policy = next(
        settings.strategy_policy(strategy)
        for strategy in settings.strategies
        if settings.strategy_model(strategy) == model_id
    )
    cutoffs = resolve_cutoffs(
        policy, transform_for(settings, model_id, state), calibration_scores
    )
    return PreparedModel(model_id, state, cutoffs.selected, cutoffs.native)


@progress.activity("Prepare treatment-cure probabilities")
def _prepare_cures(settings: Settings, inputs: InputData, root: Path) -> CureModel:
    from riskonomix.survival_model import prepare_survival

    write_json(
        root / "metadata/uncured_survival.json",
        prepare_survival(settings, inputs).records(),
    )
    e = settings.execution
    key = fingerprints(settings)["clinical_calibration"]
    records = cache_read(e.cache_root, "clinical_calibration", key, e.use_cache)
    if records is None:
        model = fit_cures(settings, inputs)
        records = model.records()
        if model.success:
            cache_write(e.cache_root, "clinical_calibration", key, records, e.use_cache)
    else:
        progress.notice("  Reused cached treatment-cure fit")
        model = CureModel.from_records(records)
    save_table(
        root, "clinical_calibration", records_frame("clinical_calibration", records)
    )
    write_json(
        root / "metadata" / "clinical_calibration.json",
        {
            "fingerprint": key,
            "method": "unscreened, probability-weighted reference tumors; ten-year all-cause-survival mixture",
            "reference_tumors": settings.clinical_calibration.reference_tumors,
            "retained_study_women": 0,
            "cells": len(records),
            "failed_cells": sum(not cell.success for cell in model.cells),
            "unmatched_cells": sum(not cell.target_matched for cell in model.cells),
            "previous_upper_boundaries": sum(
                cell.previous_status == "upper_boundary" for cell in model.cells
            ),
            "previous_lower_boundaries": sum(
                cell.previous_status == "lower_boundary" for cell in model.cells
            ),
            "eligible_diagnosis_weight": sum(
                cell.diagnosis_weight for cell in model.cells
            ),
            "terminal_diagnosis_weight": sum(
                cell.terminal_diagnosis_weight for cell in model.cells
            ),
            "boundary_cells": sum(cell.boundary_solution for cell in model.cells),
            "maximum_absolute_residual": max(
                (
                    abs(cell.residual)
                    for cell in model.cells
                    if cell.residual is not None
                ),
                default=None,
            ),
        },
    )
    if not model.success:
        failures = [
            f"{cell.stage}/{cell.age_group}/{cell.size_group}/{cell.subtype}: {cell.reason}"
            for cell in model.cells
            if not cell.success
        ]
        raise ValueError("Undefined clinical cure calibration: " + "; ".join(failures))
    unmatched = sum(not cell.target_matched for cell in model.cells)
    if unmatched:
        progress.notice(
            f"Clinical cure fitting: {unmatched}/{len(model.cells)} survival targets unmatched; see clinical diagnostics in the report.",
            warning=True,
        )
    return model


@progress.activity("Prepare mammography detection and independent check")
def _prepare_detection(
    settings: Settings, inputs: InputData, root: Path
) -> DetectionModel:
    e = settings.execution
    key = fingerprints(settings)["detection_calibration"]
    saved: Any = cache_read(e.cache_root, "detection_calibration", key, e.use_cache)
    if saved is None:
        model, calibration, validation, metadata = fit_detection(settings, inputs)
        saved = dict(
            model=model.to_dict(),
            calibration=calibration,
            validation=validation,
            metadata=metadata,
        )
        if metadata.get("calculation_defined", True):
            cache_write(e.cache_root, "detection_calibration", key, saved, e.use_cache)
    else:
        progress.notice("  Reused cached mammography calibration and validation")
        progress.finish_step("reused")
        progress.start_step("mammography_validation")
        progress.finish_step("reused")
    model = DetectionModel(**cast(dict[str, Any], saved["model"]))
    for name in ("calibration", "validation"):
        save_table(
            root,
            f"detection_{name}",
            records_frame(f"detection_{name}", cast(list[dict[str, Any]], saved[name])),
        )
    save_table(
        root,
        "detection_curves",
        records_frame("detection_curves", model.records()),
    )
    metadata = {
        **cast(dict[str, Any], saved["metadata"]),
        "fingerprint": key,
        "model": model.to_dict(),
    }
    write_json(root / "metadata/detection_calibration.json", metadata)
    if not metadata.get("calculation_defined", True):
        raise ValueError(f"Undefined digital detection fit: {metadata['reason']}")
    total = len(saved["validation"])
    matched = int(cast(Any, metadata.get("matched_validation_targets", total)))
    if matched < total:
        progress.notice(
            f"Mammography independent check: {matched}/{total} sensitivity targets within reporting tolerance; see the report.",
            warning=True,
        )
    return model


def predict_model(
    settings: Settings, model: PreparedModel, histories: tuple[History, ...]
) -> np.ndarray:
    generator = generator_for(settings, model.model_id)
    endpoints = tuple(endpoint_for(h, settings) for h in histories)
    draws = noise_for(histories, settings, model.model_id)
    if isinstance(generator, EmpiricalGenerator) and isinstance(
        model.state, EmpiricalConstruction
    ):
        return generator.predict(
            endpoints, draws, model.state, **empirical_covariates(histories)
        )
    if isinstance(generator, ROCCurveGenerator) and isinstance(
        model.state, ROCConstruction
    ):
        return generator.predict(endpoints, draws, model.state)
    if isinstance(
        generator, (GaussianCIndexGenerator, FamilyAUCGenerator)
    ) and isinstance(model.state, FitResult):
        return generator.predict(endpoints, draws, model.state)
    raise ValueError("Prepared prediction state and generator disagree")


@progress.activity("Prepare prediction models and independent checks")
def _fit_models(
    settings: Settings,
    histories: tuple[History, ...],
    root: Path,
    *,
    _reuse: PreparedStudy | None = None,
) -> tuple[PreparedModel, ...]:
    progress.stage("Prepare and check prediction models")
    calibration = tuple(h for h in histories if h.role == "calibration")
    validation = tuple(h for h in histories if h.role == "validation")
    evaluation = tuple(h for h in histories if h.role == "evaluation")
    endpoint_evaluation = tuple(endpoint_for(h, settings) for h in evaluation)
    plan = prediction_preparation(settings)
    endpoint_cal = tuple(endpoint_for(h, settings) for h in calibration)
    endpoint_val = tuple(endpoint_for(h, settings) for h in validation)
    pending: list[
        tuple[str, PreparedFit | ROCConstruction | EmpiricalConstruction, np.ndarray]
    ] = []
    fit_rows, validation_rows, traces = [], [], []
    roc_rows: dict[str, list[dict[str, Any]]] = {
        name: []
        for name in (
            "roc_vertices",
            "auc_operating_points",
            "roc_intervals",
            "roc_operating_points",
            "roc_empirical",
            "roc_summary",
        )
    }
    e = settings.execution
    history_key = fingerprints(settings)["histories"]
    failed = []
    for model_id in settings.models:
        calibration = (
            tuple(h for h in histories if h.role == "calibration")
            if model_id in plan.calibration_models
            else ()
        )
        endpoint_cal = tuple(endpoint_for(h, settings) for h in calibration)
        progress.start_step(f"model:{model_id}")
        generator = generator_for(settings, model_id)
        key = model_fingerprint(settings, model_id, history_key)
        if (
            _reuse is not None
            and prediction_preparation(settings)
            == prediction_preparation(_reuse.settings)
            and settings.population.replications
            == _reuse.settings.population.replications
            and settings.population.cohort_n == _reuse.settings.population.cohort_n
            and fingerprints(settings)["histories"]
            == fingerprints(_reuse.settings)["histories"]
            and model_id in _reuse.settings.models
            and key
            == model_fingerprint(
                _reuse.settings, model_id, fingerprints(_reuse.settings)["histories"]
            )
        ):
            original = next(m for m in _reuse.models if m.model_id == model_id)
            pending.append(
                (
                    model_id,
                    original.state,
                    predict_model(settings, original, calibration)
                    if calibration
                    else np.empty(0),
                )
            )
            for name, rows in {
                "calibration": fit_rows,
                "validation": validation_rows,
                "traces": traces,
                **roc_rows,
            }.items():
                rows.extend(
                    pl.read_parquet(_reuse.output_dir / "tables" / f"{name}.parquet")
                    .filter(pl.col("model_id") == model_id)
                    .to_dicts()
                )
            progress.finish_step("reused")
            if model_id in plan.validation_models:
                progress.start_step(f"validation:{model_id}")
                progress.finish_step("reused")
            continue
        cached = cache_read(e.cache_root, "models", key, e.use_cache)
        if isinstance(generator, EmpiricalGenerator):
            empirical_spec = settings.model_definition(model_id)
            assert isinstance(empirical_spec, EmpiricalDefinition)
            empirical_source = load_empirical(
                empirical_spec,
                (
                    root / "metadata" / "empirical" / model_id / "source.csv"
                ).read_bytes(),
            )
            if empirical_source.covariates:
                available = {(r[0], r[3]) for r in empirical_source.covariates}
                required = {
                    (outcome, density)
                    for outcome in ("case", "control")
                    for density in "ABCD"
                }
                if missing := required - available:
                    raise ValueError(
                        f"Empty required empirical class/density groups: {sorted(missing)}"
                    )
            if (
                empirical_source.fingerprint
                != load_empirical(empirical_spec).fingerprint
            ):
                raise ValueError(
                    "Empirical source changed after its input snapshot; prepare again"
                )
            if cached is None:
                empirical_state = generator.construct(empirical_source)
                result = {"construction": asdict(empirical_state)}
                cache_write(e.cache_root, "models", key, result, e.use_cache)
            else:
                result = cached
                empirical_state = empirical_construction_from_dict(
                    result["construction"]
                )
            if empirical_state.input_fingerprint != empirical_source.fingerprint:
                raise ValueError(
                    "Stale empirical construction: source fingerprint changed"
                )
            scores = generator.predict(
                endpoint_cal,
                noise_for(calibration, settings, model_id),
                empirical_state,
                **empirical_covariates(calibration),
            )
            fit_rows.append(
                empirical_calibration_record(empirical_state, endpoint_cal, scores)
            )
            pending.append((model_id, empirical_state, scores))
            continue
        if isinstance(generator, ROCCurveGenerator):
            spec = settings.model_definition(model_id)
            assert isinstance(spec, ROCDefinition)
            source = load_roc(
                spec,
                settings.prediction.endpoint,
                (root / "metadata" / "roc" / model_id / "source.csv").read_bytes(),
            )
            if (
                source.fingerprint
                != load_roc(spec, settings.prediction.endpoint).fingerprint
            ):
                raise ValueError(
                    "ROC source changed after its input snapshot; prepare again"
                )
            if cached is None:
                with progress.task(
                    f"Construct {progress.strategy_label(model_id)} from ROC"
                ):
                    state = generator.construct(source)
                    result = {"construction": asdict(state)}
                cache_write(e.cache_root, "models", key, result, e.use_cache)
            else:
                progress.notice(
                    f"  Reused cached ROC construction: {progress.strategy_label(model_id)}"
                )
                result = cached
                state = construction_from_dict(result["construction"])
            if state.input_fingerprint != source.fingerprint:
                raise ValueError(
                    "Stale ROC construction: saved input fingerprint changed"
                )
            scores = generator.predict(
                endpoint_cal, noise_for(calibration, settings, model_id), state
            )
            fit_rows.append(calibration_record(state, endpoint_cal, scores))
            details = roc_diagnostics(
                state,
                endpoint_evaluation,
                generator.predict(
                    endpoint_evaluation,
                    noise_for(evaluation, settings, model_id),
                    state,
                ),
                settings.prediction.cindex_score_tie_tolerance,
            )
            for j, ((fpr, tpr), threshold) in enumerate(
                zip(state.curve.vertices, state.curve.boundaries, strict=True)
            ):
                roc_rows["roc_vertices"].append(
                    {
                        "model_id": model_id,
                        "point_index": j,
                        "fpr": fpr,
                        "tpr": tpr,
                        "threshold": threshold,
                    }
                )
            for j, (low, high, control, case) in enumerate(state.curve.intervals()):
                roc_rows["roc_intervals"].append(
                    {
                        "model_id": model_id,
                        "segment_index": j,
                        "score_lower": low,
                        "score_upper": high,
                        "control_mass": control,
                        "case_mass": case,
                    }
                )
            roc_rows["roc_operating_points"].extend(details["operating_points"])
            roc_rows["roc_empirical"].extend(details["empirical"])
            roc_rows["roc_summary"].append(
                {
                    "model_id": model_id,
                    "definition_id": model_id,
                    "theoretical_auc": state.theoretical_auc,
                    "published_auc": spec.source.published_auc,
                    "published_cindex": spec.source.published_cindex,
                    "secondary_cindex": details["secondary_cindex"],
                    "secondary_cindex_reason": details["secondary_cindex_reason"],
                    "secondary_cindex_role": "not_targeted",
                }
            )
            pending.append((model_id, state, scores))
            continue
        analytic = isinstance(generator, (GaussianAUCGenerator, FamilyAUCGenerator))
        if cached is None:
            with progress.task(
                f"{'Construct' if analytic else 'Calibrate'} {progress.strategy_label(model_id)}"
            ):
                fit = (
                    generator.construct()
                    if analytic
                    else generator.fit(
                        endpoint_cal, noise_for(calibration, settings, model_id)
                    )
                )
            result = {"fit": asdict(fit), "validation": None}
            if fit.success and not analytic:
                progress.start_step(f"validation:{model_id}")
                with progress.task(f"Validate {progress.strategy_label(model_id)}"):
                    val = validate_scores(
                        model_id,
                        fit.generator,
                        endpoint_val,
                        generator.predict(
                            endpoint_val, noise_for(validation, settings, model_id), fit
                        ),
                        coefficient=fit.coefficient,
                        target=fit.target,
                        tie_tolerance=generator.tie_tolerance,
                        bootstrap_samples=generator.bootstrap_samples,
                        confidence=generator.confidence,
                    )
                result["validation"] = asdict(val)
            cache_write(e.cache_root, "models", key, result, e.use_cache)
        else:
            progress.notice(
                f"  Reused prepared prediction model: {progress.strategy_label(model_id)}"
            )
            raw_fit = dict(cached["fit"])
            raw_fit["trace"] = tuple(tuple(v) for v in raw_fit["trace"])
            raw_fit["sample_counts"] = tuple(tuple(v) for v in raw_fit["sample_counts"])
            if raw_fit.get("law") is not None:
                raw_fit["law"] = AUCLaw.from_dict(raw_fit["law"])
            fit = FitResult(**raw_fit)
            result = cached
            progress.finish_step("reused")
            if not analytic:
                progress.start_step(f"validation:{model_id}")
                progress.finish_step("reused")
        fit_rows.append(
            {
                **{k: v for k, v in asdict(fit).items() if k != "law"},
                "sample_counts": dict(fit.sample_counts),
                "preparation_kind": "construction" if analytic else "fitting",
                "theoretical_auc": fit.law.theoretical_auc if fit.law else None,
            }
        )
        if fit.law is not None:
            details = family_diagnostics(
                model_id,
                fit.law,
                [ep.status for ep in endpoint_evaluation],
                generator.predict(
                    endpoint_evaluation, noise_for(evaluation, settings, model_id), fit
                ),
                settings.prediction.noise_mean,
                settings.prediction.noise_sd,
            )
            roc_rows["auc_operating_points"].extend(details["operating_points"])
            roc_rows["roc_empirical"].extend(details["empirical"])
        for index, (coefficient, achieved) in enumerate(fit.trace):
            traces.append(
                {
                    "model_id": model_id,
                    "evaluation": index,
                    "coefficient": coefficient,
                    "achieved": achieved,
                    "target": fit.target,
                }
            )
        if fit.success:
            scores = generator.predict(
                endpoint_cal, noise_for(calibration, settings, model_id), fit
            )
            pending.append((model_id, fit, scores))
            if analytic:
                continue
            validation_result = result["validation"]
            if not isinstance(validation_result, dict):
                raise ValueError("Successful fitted-model cache lacks validation")
            validation_rows.append(
                {
                    **validation_result,
                    "sample_counts": dict(validation_result["sample_counts"]),
                    "theoretical_auc": fit.law.theoretical_auc if fit.law else None,
                }
            )
        else:
            failed.append(f"{model_id}: {fit.reason}")
    for name, rows in {
        "calibration": fit_rows,
        "validation": validation_rows,
        "traces": traces,
        **roc_rows,
    }.items():
        save_table(root, name, records_frame(name, rows))
    if failed:
        raise ValueError("; ".join(failed))
    # Persist completed native fits/ROC diagnostics before a selected scale can fail.
    models = [
        _prepared_model(settings, key, state, scores) for key, state, scores in pending
    ]
    write_json(root / "metadata" / "models.json", [asdict(m) for m in models])
    mappings = {
        m.model_id: transform_for(settings, m.model_id, m.state) for m in models
    }
    write_json(
        root / "metadata" / "score_scales.json",
        [mapping.metadata(settings.screening) for mapping in mappings.values()],
    )
    operating = [
        row
        for key, mapping in mappings.items()
        for row in mapping.operating_points(
            [
                point
                for point in roc_rows["roc_operating_points"]
                if point["model_id"] == key
            ]
        )
    ]
    save_table(
        root,
        "score_scale_operating_points",
        records_frame("score_scale_operating_points", operating),
    )
    return tuple(models)


@progress.activity("Generate baseline prediction scores")
def _prediction_rows(
    settings: Settings,
    histories: tuple[History, ...],
    models: tuple[PreparedModel, ...],
) -> dict[str, pl.DataFrame]:
    """Generate complete population assignments before any clinical chunk runs."""
    frames: list[pl.DataFrame] = []
    diagnostics, traces, subgroups, distributions = [], [], [], []
    support_rows = []
    if models:
        progress.start_step("scores")
    allocation = settings.prediction.age_density_allocation
    plan = prediction_preparation(settings)
    groups: dict[tuple[str, int], list[History]] = {}
    for history in histories:
        groups.setdefault((history.role, history.replication), []).append(history)
    order = {"calibration": 0, "validation": 1, "evaluation": 2}
    history_key = fingerprints(settings)["histories"]
    failed = False
    for model in models:
        mapping = transform_for(settings, model.model_id, model.state)
        calibration_coefficient = None
        definition = settings.model_definition(model.model_id)
        generator = definition.generator
        for role, replication in sorted(groups, key=lambda x: (order[x[0]], x[1])):
            if not plan.uses(model.model_id, role):
                continue
            population = tuple(groups[(role, replication)])
            endpoints = tuple(endpoint_for(h, settings) for h in population)
            ages = np.asarray([h.entry_age for h in population])
            densities = np.asarray(
                [density_at(h.density, h.entry_age) for h in population]
            )
            original_key = digest(
                [
                    model_fingerprint(settings, model.model_id, history_key),
                    history_key,
                    role,
                    replication,
                    [h.woman_id for h in population],
                ]
            )
            original_tables = cached_tables(
                settings.execution.cache_root,
                "original_scores",
                original_key,
                settings.execution.use_cache,
            )
            if original_tables is None:
                original = predict_model(settings, model, population)
                cache_tables(
                    settings.execution.cache_root,
                    "original_scores",
                    original_key,
                    {"original_scores": pl.DataFrame({"score": original})},
                    settings.execution.use_cache,
                )
            else:
                original = original_tables["original_scores"]["score"].to_numpy()
            scores = original
            eligible = np.zeros(len(population), dtype=bool)
            effects = settings.models[model.model_id].covariate_effects
            if (
                isinstance(model.state, EmpiricalConstruction)
                and model.state.covariates
            ):
                from riskonomix.empirical import sampling_support

                support_rows.extend(
                    dict(
                        row, model_id=model.model_id, role=role, replication=replication
                    )
                    for row in sampling_support(model.state, endpoints, ages, densities)
                )
            if allocation.enabled or effects is not None:
                eligible_statuses = (
                    CINDEX_ELIGIBLE if generator == "gaussian_cindex" else AUC_ELIGIBLE
                )
                eligible = np.asarray(
                    [e.status in eligible_statuses for e in endpoints]
                )
                noise = np.fromiter(
                    (
                        rng_for(
                            settings.execution.seed,
                            h.role,
                            h.replication,
                            h.candidate,
                            "prediction_allocation_v1",
                            allocation.seed,
                            settings.models[model.model_id].noise_identity,
                            0,
                        ).normal()
                        for h in population
                    ),
                    dtype=float,
                    count=len(population),
                )
                if effects is not None:
                    noise = ndtri(
                        residual_percentiles(population, settings, model.model_id)
                    )
                result = allocate_scores(
                    endpoints,
                    original,
                    ages,
                    densities,
                    noise,
                    allocation,
                    generator=generator,
                    outcome_effects=effects,
                    target=getattr(definition, "target", None),
                    tie_tolerance=settings.prediction.cindex_score_tie_tolerance,
                    initial_coefficient=getattr(model.state, "coefficient", 0.0),
                    fixed_coefficient=calibration_coefficient
                    if role == "validation"
                    else None,
                )
                scores = result.scores
                if role == "calibration":
                    calibration_coefficient = result.coefficient
                row, trace, subgroup = diagnostic_rows(
                    settings,
                    model.model_id,
                    role,
                    replication,
                    endpoints,
                    original,
                    result,
                    ages,
                    densities,
                )
                diagnostics.append(row)
                traces.extend(trace)
                subgroups.extend(subgroup)
                failed = row["tuned"] and not row["target_matched"]
            # Allocation and metric tolerances use the frozen native scale.
            # Cutoffs are checked separately after loading this policy-independent cache.
            combined = mapping.apply(np.concatenate((original, scores)))
            shown_original, shown_scores = (
                combined[: len(original)],
                combined[len(original) : 2 * len(original)],
            )
            frames.append(
                pl.DataFrame(
                    {
                        "woman_id": [h.woman_id for h in population],
                        "role": [role] * len(population),
                        "replication": np.full(len(population), replication),
                        "model_id": [model.model_id] * len(population),
                        "native_original_score": original,
                        "native_score": scores,
                        "original_score": shown_original,
                        "score": shown_scores,
                        "scoring_age": ages,
                        "scoring_density": densities.tolist(),
                        "allocation_eligible": eligible,
                        "endpoint_status": [e.status for e in endpoints],
                        "endpoint_time": [e.time for e in endpoints],
                        "signal": [e.signal for e in endpoints],
                        # Policy cutoffs are attached after loading the score cache.
                        "threshold_lower": [None] * len(population),
                        "threshold_upper": [None] * len(population),
                        "native_threshold_lower": [None] * len(population),
                        "native_threshold_upper": [None] * len(population),
                    },
                    schema=TABLE_SCHEMAS["predictions"],
                )
            )
            if failed:
                break
        if failed:
            break
    predictions = pl.concat(frames) if frames else records_frame("predictions", [])
    for model in models:
        population = predictions.filter(
            (pl.col("model_id") == model.model_id) & (pl.col("role") == "evaluation")
        )
        if population.is_empty():
            continue
        distributions.extend(
            distribution_rows(
                model.model_id,
                transform_for(settings, model.model_id, model.state),
                population["endpoint_status"].to_list(),
                population["original_score"].to_numpy(),
                population["score"].to_numpy(),
                settings.presentation.score_distribution_bins,
            )
        )
    return {
        "predictions": predictions,
        "sampling_support": records_frame("sampling_support", support_rows),
        "allocation_diagnostics": records_frame("allocation_diagnostics", diagnostics),
        "allocation_traces": records_frame("allocation_traces", traces),
        "allocation_subgroups": records_frame("allocation_subgroups", subgroups),
        "score_distributions": records_frame("score_distributions", distributions),
    }


def _clinical_chunk(
    args: tuple[
        Settings,
        tuple[History, ...],
        tuple[PreparedStrategy, ...],
        CureModel,
        DetectionModel,
        dict[str, str],
        dict[str, np.ndarray],
        tuple[str, ...],
    ],
) -> ChunkResult:
    settings, histories, models, cures, detector, stage_keys, scores, skip = args
    e = settings.execution
    model_map = {m.strategy_id: m for m in models}
    inputs = load_inputs(settings.inputs.directory)
    branches = {}
    reused = True
    for strategy in settings.strategies:
        if strategy in skip:
            continue
        branch = model_map[strategy]
        model = branch if branch.model_id is not None else None
        selected_scores = (
            scores.get(branch.model_id) if branch.model_id is not None else None
        )
        branch_settings = settings.model_copy(update={"screening": branch.screening})
        key = digest(
            [
                stage_keys[f"branch:{strategy}"],
                [h.woman_id for h in histories],
                {
                    "thresholds": model.thresholds,
                    "native_thresholds": model.native_thresholds,
                }
                if model
                else None,
                selected_scores.tolist() if selected_scores is not None else None,
            ]
        )
        cached = cache_read(e.cache_root, "clinical_chunks", key, e.use_cache)
        if cached is None:
            reused = False
            cached = [
                simulate_branch(
                    history,
                    strategy,
                    float(selected_scores[index])
                    if selected_scores is not None
                    else None,
                    model.thresholds if model else None,
                    branch_settings,
                    inputs,
                    cures,
                    detector,
                )
                for index, history in enumerate(histories)
            ]
            cache_write(e.cache_root, "clinical_chunks", key, cached, e.use_cache)
        branches[strategy] = cached
    result: dict[str, list[dict[str, Any]]] = {}
    for index in range(len(histories)):
        for strategy in settings.strategies:
            if strategy in skip:
                continue
            for table, records in branches[strategy][index].items():
                result.setdefault(table, []).extend(records)
    return ChunkResult(result, reused)


def valuation_settings(settings: Settings) -> ValuationSettings:
    e = settings.economics
    fields = (
        "cost_discount_rate",
        "health_discount_rate",
        "age_bands",
        "true_workup_costs",
        "false_biopsy_costs",
        "treatment_costs",
        "terminal_costs",
        "annual_followup_costs",
        "utility_ages",
        "utility_values",
        "stage_utility_decrements",
        "stage_decrement_durations",
        "utility_min",
        "utility_max",
    )
    return ValuationSettings(
        **{k: getattr(e, k) for k in fields},
        stages=settings.treatment.stages,
        prediction_costs={
            strategy: e.prediction_cost if cost is None else cost
            for strategy in settings.strategies
            for model_id in (settings.strategy_model(strategy),)
            if model_id is not None
            for cost in (settings.models[model_id].prediction_cost,)
        },
        event_costs={
            "screening": e.screening_cost,
            "prediction": e.prediction_cost,
            "workup_false_imaging": e.false_imaging_cost,
        },
        harm_decrements={
            "screening": e.screening_harm_decrement,
            "diagnostic": e.diagnostic_harm_decrement,
        },
    )


@dataclass(frozen=True)
class PreparedStudy:
    settings: Settings
    histories: tuple[History, ...]
    models: tuple[PreparedModel, ...]
    cures: CureModel
    detector: DetectionModel
    output_dir: Path
    prepared_fingerprint: str
    source: str
    overrides_json: str

    @progress.operation("Run prepared study")
    def run(
        self,
        *,
        overrides: dict[str, Any] | None = None,
        _output_dir: Path | None = None,
        reuse_bundle: Path | None = None,
        analysis: Analysis | None = None,
        renderer: Renderer | None = None,
    ) -> StudyResults:
        if _output_dir is not None:
            return self._run(
                overrides=overrides,
                _output_dir=_output_dir,
                _reuse_bundle=reuse_bundle,
                analysis=analysis,
                renderer=renderer,
            )
        settings = (
            self.settings
            if not overrides
            else Settings.model_validate(
                merge_checked(
                    self.settings.model_dump(mode="json"), expand_overrides(overrides)
                )
            )
        )
        with experiment_lock(settings):
            return self._run(
                overrides=overrides,
                _reuse_bundle=reuse_bundle,
                analysis=analysis,
                renderer=renderer,
            )

    def _run(
        self,
        *,
        overrides: dict[str, Any] | None = None,
        _output_dir: Path | None = None,
        _reuse_bundle: Path | None = None,
        analysis: Analysis | None = None,
        renderer: Renderer | None = None,
    ) -> StudyResults:
        settings = self.settings
        if overrides:
            settings = Settings.model_validate(
                merge_checked(
                    settings.model_dump(mode="json"), expand_overrides(overrides)
                )
            )
        # Prepared fits cannot be silently used with different science or changed code.
        try:
            with progress.task("Check prepared inputs", log=False):
                load_inputs(settings.inputs.directory)
        except Exception as exc:
            root = _output_dir or new_bundle(
                settings,
                self.source,
                {
                    **json.loads(self.overrides_json),
                    "prepared_run_overrides": overrides or {},
                },
            )
            stage_status(root, "inputs", "failed", str(exc))
            refresh_manifest(root)
            raise StageError(f"inputs failed: {exc}", root) from exc
        keys = fingerprints(settings)
        if (
            digest(
                [
                    keys["models"],
                    keys["scores"],
                    keys["clinical_calibration"],
                    keys["detection_calibration"],
                ]
            )
            != self.prepared_fingerprint
        ):
            raise ValueError(
                "Stale prepared inputs: histories, prediction, cure or detection settings/code changed"
            )
        models = self.models
        if (
            settings.screening.cutoff_specification
            != self.settings.screening.cutoff_specification
        ):
            calibration = tuple(h for h in self.histories if h.role == "calibration")
            models = tuple(
                _prepared_model(
                    settings,
                    model.model_id,
                    model.state,
                    predict_model(settings, model, calibration)
                    if calibration
                    else np.empty(0),
                )
                for model in models
            )
        root = _output_dir or new_bundle(
            settings,
            self.source,
            {
                **json.loads(self.overrides_json),
                "prepared_run_overrides": overrides or {},
            },
        )
        if root != self.output_dir:
            progress.stage("Load prepared populations and clinical fits")
            try:
                save_inputs(root, settings)
            except Exception as exc:
                stage_status(root, "inputs", "failed", str(exc))
                refresh_manifest(root)
                raise StageError(f"inputs failed: {exc}", root) from exc
            prepared_tables = (
                "histories",
                "density_diagnostics",
                "endpoints",
                "calibration",
                "validation",
                "traces",
                "roc_vertices",
                "auc_operating_points",
                "roc_intervals",
                "roc_operating_points",
                "roc_empirical",
                "roc_summary",
                "score_scale_operating_points",
                "clinical_calibration",
                "detection_calibration",
                "detection_validation",
                "detection_curves",
            )
            for name in progress.track(
                prepared_tables,
                "Load and copy prepared tables",
                len(prepared_tables),
                "tables",
                eta=False,
                describe=lambda name: f"Load prepared {name}.parquet",
            ):
                if not retains_table(root, name):
                    continue
                save_table(
                    root,
                    name,
                    pl.read_parquet(self.output_dir / "tables" / f"{name}.parquet"),
                )
            write_json(root / "metadata" / "models.json", [asdict(m) for m in models])
            write_json(
                root / "metadata" / "score_scales.json",
                [
                    transform_for(settings, m.model_id, m.state).metadata(
                        settings.screening
                    )
                    for m in models
                ],
            )
            write_json(
                root / "metadata" / "clinical_calibration.json",
                read_json(self.output_dir / "metadata" / "clinical_calibration.json"),
            )
            write_json(
                root / "metadata/uncured_survival.json",
                read_json(self.output_dir / "metadata/uncured_survival.json"),
            )
            write_json(
                root / "metadata/detection_calibration.json",
                read_json(self.output_dir / "metadata/detection_calibration.json"),
            )
            write_json(
                root / "metadata" / "diagnostics.json",
                read_json(self.output_dir / "metadata" / "diagnostics.json"),
            )
        for stage in (
            "inputs",
            "clinical_calibration",
            "detection_calibration",
            "histories",
            "models",
        ):
            stage_status(root, stage, "complete")
        scenarios = (
            expand_scenarios(settings) if "sensitivity" in settings.analyses else ()
        )
        if scenarios and root != self.output_dir:
            announce_scenarios(scenarios)
        stage = "predictions"
        if settings.models:
            progress.start_step("scores")
        progress.stage("Run screening experiment")
        try:
            e = settings.execution
            standard = e.artifacts == "standard"
            if (
                _reuse_bundle is not None
                and not (_reuse_bundle / "tables/predictions.parquet").exists()
            ):
                _reuse_bundle = None
            stage_keys = fingerprints(settings)
            reuse_keys = (
                read_json(_reuse_bundle / "metadata/provenance.json")["fingerprints"]
                if _reuse_bundle
                else {}
            )
            prediction_tables = (
                {
                    name: pl.read_parquet(_reuse_bundle / "tables" / f"{name}.parquet")
                    for name in (
                        "predictions",
                        "sampling_support",
                        "allocation_diagnostics",
                        "allocation_traces",
                        "allocation_subgroups",
                        "score_distributions",
                    )
                }
                if _reuse_bundle and reuse_keys.get("scores") == stage_keys["scores"]
                else cached_tables(
                    e.cache_root, "predictions", stage_keys["scores"], e.use_cache
                )
            )
            if prediction_tables is None:
                prediction_tables = _prediction_rows(settings, self.histories, models)
                for name, table in prediction_tables.items():
                    save_table(root, name, table)
                failures = prediction_tables["allocation_diagnostics"].filter(
                    pl.col("tuned") & ~pl.col("target_matched")
                )
                if not failures.is_empty():
                    raise ValueError(
                        "Allocation calibration failed: "
                        + "; ".join(
                            f"{r['model_id']} {r['role']}:{r['replication']}: "
                            f"{r['reason']} (achieved={r['final_cindex']}, residual={r['residual']})"
                            for r in failures.to_dicts()
                        )
                    )
                cache_tables(
                    e.cache_root,
                    "predictions",
                    stage_keys["scores"],
                    prediction_tables,
                    e.use_cache,
                )
            else:
                progress.notice("  Reused cached baseline prediction scores")
                progress.finish_step("reused")
            if models:
                prediction_tables["predictions"] = (
                    prediction_tables["predictions"]
                    .with_columns(
                        pl.col("model_id")
                        .replace_strict(
                            {m.model_id: m.thresholds[j] for m in models},
                            return_dtype=pl.Float64,
                        )
                        .alias(name)
                        for j, name in enumerate(("threshold_lower", "threshold_upper"))
                    )
                    .with_columns(
                        pl.col("model_id")
                        .replace_strict(
                            {
                                m.model_id: m.native_thresholds[j]
                                if m.native_thresholds is not None
                                else None
                                for m in models
                            },
                            return_dtype=pl.Float64,
                        )
                        .alias(name)
                        for j, name in enumerate(
                            ("native_threshold_lower", "native_threshold_upper")
                        )
                    )
                )
            for name, table in prediction_tables.items():
                save_table(root, name, table)
            # A policy override can introduce new interpolated boundaries. Check
            # them against every saved score, including when scores came from cache.
            predictions = prediction_tables["predictions"]
            for model in models:
                selected = predictions.filter(pl.col("model_id") == model.model_id)
                mapping = transform_for(settings, model.model_id, model.state)
                shown = mapping.apply(
                    np.concatenate(
                        (
                            selected["native_original_score"].to_numpy(),
                            selected["native_score"].to_numpy(),
                            model.native_thresholds or (),
                        )
                    )
                )
                n = len(selected)
                if (
                    not np.array_equal(shown[:n], selected["original_score"])
                    or not np.array_equal(shown[n : 2 * n], selected["score"])
                    or (
                        model.native_thresholds is not None
                        and not np.array_equal(shown[-2:], model.thresholds)
                    )
                ):
                    raise ValueError(
                        f"{model.model_id}: saved score scale or screening cutoffs do not reconcile"
                    )
            stage_status(root, stage, "complete")
            stage = "clinical"
            prepared_strategies = prepare_strategies(settings, models, predictions)
            save_table(
                root,
                "strategy_cutoffs",
                pl.from_dicts(
                    [
                        {
                            "strategy": s.strategy_id,
                            "model_id": s.model_id,
                            "threshold_lower": s.thresholds[0]
                            if s.thresholds
                            else None,
                            "threshold_upper": s.thresholds[1]
                            if s.thresholds
                            else None,
                            "native_threshold_lower": s.native_thresholds[0]
                            if s.native_thresholds
                            else None,
                            "native_threshold_upper": s.native_thresholds[1]
                            if s.native_thresholds
                            else None,
                        }
                        for s in prepared_strategies
                    ],
                    schema_overrides={
                        "model_id": pl.String,
                        **dict.fromkeys(
                            (
                                "threshold_lower",
                                "threshold_upper",
                                "native_threshold_lower",
                                "native_threshold_upper",
                            ),
                            pl.Float64,
                        ),
                    },
                ),
            )
            progress.start_step("clinical")
            evaluation = tuple(h for h in self.histories if h.role == "evaluation")
            evaluation_ids = pl.DataFrame(
                {"woman_id": [h.woman_id for h in evaluation]}
            )
            evaluation_scores = {}
            for model in models:
                selected = evaluation_ids.join(
                    prediction_tables["predictions"]
                    .filter(
                        (pl.col("role") == "evaluation")
                        & (pl.col("model_id") == model.model_id)
                    )
                    .select("woman_id", "score"),
                    on="woman_id",
                    how="left",
                    validate="1:1",
                    maintain_order="left",
                )
                if selected["score"].null_count():
                    raise ValueError(
                        "Saved predictions lack an evaluation woman's final score"
                    )
                evaluation_scores[model.model_id] = selected["score"].to_numpy()
            e = settings.execution
            reuse_strategies = tuple(
                strategy
                for strategy in settings.strategies
                if reuse_keys.get(f"branch:{strategy}")
                == stage_keys[f"branch:{strategy}"]
            )
            tasks = (
                [
                    (
                        settings,
                        evaluation[start : start + e.chunk_size],
                        prepared_strategies,
                        self.cures,
                        self.detector,
                        stage_keys,
                        {
                            key: values[start : start + e.chunk_size]
                            for key, values in evaluation_scores.items()
                        },
                        reuse_strategies,
                    )
                    for start in range(0, len(evaluation), e.chunk_size)
                ]
                if len(reuse_strategies) != len(settings.strategies)
                else []
            )
            # Convert each completed batch before collecting the next one.
            # Whole-study Python row dictionaries cost far more memory than
            # the columnar tables and need not survive clinical collection.
            combined: dict[str, list[pl.DataFrame]] = {}
            compact_values: dict[str, list[pl.DataFrame]] = {
                "patient_outcomes": [],
                "valued_events": [],
            }
            completed_by_rep = Counter()
            reused = 0
            replication_started = time.monotonic()
            with progress.task(
                "Run screening experiment", len(evaluation), "women"
            ) as active:
                active.update(
                    detail=f"Replication 1/{settings.population.replications} · {len(settings.strategies)} strategies per woman"
                )
                for work, chunk in zip(
                    tasks, _map_chunks(_clinical_chunk, tasks, settings), strict=True
                ):
                    reused += int(chunk.reused)
                    active.update(
                        detail="Collect clinical records from the completed batch"
                    )
                    if standard:
                        batch = {
                            name: records_frame(name, rows)
                            for name, rows in chunk.data.items()
                        }
                        values = value_ledgers(
                            batch["resource_events"],
                            batch["health_intervals"],
                            batch["harms"],
                            valuation_settings(settings),
                        )
                        compact_values["patient_outcomes"].append(
                            values["patient_outcomes"]
                        )
                        compact_values["valued_events"].append(
                            values["valued_events"]
                            .filter(
                                pl.col("resource").is_in(["screening", "prediction"])
                            )
                            .select(
                                "replication",
                                "woman_id",
                                "strategy",
                                "resource",
                                "time",
                                "boundary_order",
                                "cost",
                            )
                        )
                        combined.setdefault("clinical_outcomes", []).append(
                            batch["clinical_outcomes"]
                        )
                        del batch, values
                    for table, records in () if standard else chunk.data.items():
                        combined.setdefault(table, []).append(
                            records_frame(table, records)
                        )
                        del records
                    # The ordered iterator may still hold the result envelope.
                    # Its row lists are no longer needed after conversion.
                    chunk.data.clear()
                    del chunk
                    counts = Counter(h.replication for h in work[1])
                    completed_by_rep.update(counts)
                    active.update(
                        len(work[1]),
                        detail=(
                            f"Replication {max(counts) + 1}/{settings.population.replications} · "
                            f"{len(settings.strategies)} strategies per woman · {reused:,} batches reused"
                        ),
                    )
                    for replication in counts:
                        if (
                            completed_by_rep[replication]
                            == settings.population.cohort_n
                        ):
                            progress.notice(
                                f"  Screening experiment replication {replication + 1}/{settings.population.replications} complete · {settings.population.cohort_n:,} women under {len(settings.strategies)} strategies · experiment elapsed {progress.duration(time.monotonic() - replication_started)}"
                            )
                    if active.completed < len(evaluation):
                        active.update(
                            detail=f"Replication {evaluation[active.completed].replication + 1}/{settings.population.replications} · {len(settings.strategies)} strategies per woman · {reused:,} batches reused"
                        )
            progress.stage("Assemble and save clinical records")
            tables = {}
            for name, frames in progress.track(
                combined.items(),
                "Assemble clinical tables",
                len(combined),
                "tables",
                eta=False,
                describe=lambda item: (
                    f"{item[0]} · {sum(len(frame) for frame in item[1]):,} records"
                ),
            ):
                # Restore one contiguous table, independent of execution batch
                # boundaries, and release its old buffers immediately.
                tables[name] = pl.concat(frames, rechunk=True)
                frames.clear()
            combined.clear()
            if _reuse_bundle and reuse_strategies:
                for name in (
                    "clinical_events",
                    "clinical_outcomes",
                    "resource_events",
                    "health_intervals",
                    "harms",
                ):
                    saved = pl.read_parquet(
                        _reuse_bundle / "tables" / f"{name}.parquet"
                    ).filter(pl.col("strategy").is_in(reuse_strategies))
                    tables[name] = (
                        pl.concat([tables[name], saved.select(tables[name].columns)])
                        if name in tables
                        else saved
                    )
                del saved
                progress.notice(
                    f"  Reused saved clinical records for {len(reuse_strategies)} strategies"
                )
            for name, table in progress.track(
                tables.items(), "Save clinical tables", len(tables), "tables", eta=False
            ):
                save_table(root, name, table)
            stage_status(root, stage, "complete")
            stage = "valuation"
            from riskonomix.result_views import clinical_summary

            save_table(
                root, "clinical_summary", clinical_summary(tables["clinical_outcomes"])
            )
            progress.start_step("valuation")
            progress.stage("Calculate costs and health outcomes")
            valuation_tables = cached_tables(
                e.cache_root, "valuation", stage_keys["valuation"], e.use_cache
            )
            if valuation_tables is None:
                values = (
                    {
                        name: pl.concat(frames, rechunk=True)
                        for name, frames in compact_values.items()
                    }
                    if standard
                    else value_ledgers(
                        tables["resource_events"],
                        tables["health_intervals"],
                        tables["harms"],
                        valuation_settings(settings),
                    )
                )
                outcomes = analyze_outcomes(
                    values["patient_outcomes"],
                    settings.reference,
                    settings.economics.willingness_to_pay,
                    confidence_level=settings.economics.confidence_level,
                )
                valuation_tables = {**values, **outcomes}
                cache_tables(
                    e.cache_root,
                    "valuation",
                    stage_keys["valuation"],
                    valuation_tables,
                    e.use_cache,
                )
            else:
                progress.notice("  Reused cached economic valuation and summaries")
            values = {
                name: valuation_tables[name]
                for name in ("patient_outcomes", "valued_events", "valued_intervals")
                if name in valuation_tables
            }
            for name, table in progress.track(
                valuation_tables.items(),
                "Save economic tables",
                len(valuation_tables),
                "tables",
                eta=False,
            ):
                save_table(root, name, table)
            stage_status(root, stage, "complete")
            refresh_manifest(root)
            psa_inputs = (
                (values["patient_outcomes"], values["valued_events"])
                if standard
                else None
            )
            # All large numerical tables are durable before child analyses.
            # Retaining the parent's clinical and valued intervals here would
            # double their memory footprint while each child runs.
            del tables, valuation_tables, values, table
        except Exception as exc:
            stage_status(root, stage, "failed", str(exc))
            refresh_manifest(root)
            raise StageError(f"{stage} failed: {exc}", root) from exc
        # Optional analyses and presentation fail independently, retaining completed numerics.
        for analysis_name in settings.analyses:
            progress.start_step(analysis_name)
            progress.stage("Run optional analyses")
            try:
                if analysis_name == "valuation_psa":
                    outputs = run_valuation_psa(
                        psa_inputs[0]
                        if psa_inputs is not None
                        else pl.read_parquet(root / "tables/patient_outcomes.parquet"),
                        psa_inputs[1]
                        if psa_inputs is not None
                        else pl.read_parquet(root / "tables/valued_events.parquet"),
                        settings.reference,
                        settings.economics.willingness_to_pay,
                        draws=settings.psa.draws,
                        seed=seed_for(settings.execution.seed, "valuation_psa"),
                        screening_multiplier_sd=settings.psa.screening_multiplier_sd,
                        prediction_multiplier_sd=settings.psa.prediction_multiplier_sd,
                        ceac_points=settings.psa.ceac_points,
                    )
                    for name, table in progress.track(
                        outputs.items(),
                        "Save PSA tables",
                        len(outputs),
                        "tables",
                        eta=False,
                    ):
                        save_table(root, name, table)
                elif analysis_name == "sensitivity":
                    _run_sensitivity(
                        self, settings, root, analysis=analysis, renderer=renderer
                    )
                stage_status(root, analysis_name, "complete")
            except Exception as exc:
                progress.notice(
                    f"{analysis_name.replace('_', ' ').capitalize()} failed: {exc}. Core numerical results remain saved.",
                    warning=True,
                )
                progress.finish_step("failed")
                stage_status(root, analysis_name, "failed", str(exc))
                if reporter := progress.current():
                    reporter.failure_label = None
        if "valuation_psa" not in settings.analyses:
            stage_status(
                root,
                "valuation_psa",
                "not_requested",
                "CEAC unavailable: no parameter-uncertainty analysis ran",
            )
        if "sensitivity" not in settings.analyses:
            stage_status(
                root,
                "sensitivity",
                "not_requested",
                "Disabled by experiment analysis selection",
            )
        progress.start_step("diagnostics")
        try:
            from riskonomix.diagnostics import cutoff_audit

            save_table(
                root,
                "cutoff_audit",
                records_frame(
                    "cutoff_audit",
                    cutoff_audit(self, settings, root, predictions=predictions),
                ),
            )
            stage_status(root, "diagnostics", "complete")
        except Exception as exc:
            stage_status(root, "diagnostics", "failed", str(exc))
        if analysis is None:
            stage_status(root, "analysis", "not_requested")
        else:
            try:
                analysis(self, settings, root)
                stage_status(root, "analysis", "complete")
            except Exception as exc:
                stage_status(root, "analysis", "failed", str(exc))
                progress.notice(
                    f"Application analysis failed: {exc}. Numerical results remain saved.",
                    warning=True,
                )
        refresh_manifest(root)
        result = StudyResults(root)
        if settings.presentation.render:
            # The run already owns the experiment (and parent) writer locks.
            result._render_report(renderer=renderer)
        else:
            stage_status(root, "presentation", "not_requested")
            progress.start_step("finalization")
            progress.stage("Finalize saved artifacts")
            with progress.task("Finalize bundle schemas and hashes"):
                refresh_manifest(root)
        published = publish_bundle(root, settings)
        progress.output(published)
        return StudyResults(published)


def _run_sensitivity(
    prepared: PreparedStudy,
    settings: Settings,
    root: Path,
    *,
    analysis: Analysis | None = None,
    renderer: Renderer | None = None,
) -> None:
    scenarios = expand_scenarios(settings)
    catalog = [scenario.record() for scenario in scenarios]
    completed: dict[str, tuple[str, str | None, Path | None]] = {
        "baseline": ("complete", None, root)
    }
    outputs: dict[str, list[dict[str, Any]]] = {
        name: []
        for name in (
            "sensitivity",
            "sensitivity_nmb",
            "sensitivity_performance",
            "sensitivity_clinical_diagnostics",
            "sensitivity_roc",
        )
    }

    def save() -> None:
        write_json(root / "metadata/sensitivity_catalog.json", catalog)
        flattened = [
            {
                **row,
                "changes": json.dumps(row["changes"], sort_keys=True),
                "affected_models": json.dumps(row["affected_models"]),
            }
            for row in catalog
        ]
        save_table(
            root,
            "sensitivity_catalog",
            pl.from_dicts(
                flattened,
                infer_schema_length=None,
                schema_overrides=dict.fromkeys(
                    ("reason", "bundle", "reused_from", "run_id"), pl.String
                ),
            ),
        )
        for name, rows in outputs.items():
            schema = {
                "scenario_id": pl.String,
                "area": pl.String,
                "label": pl.String,
                "status": pl.String,
                "bundle": pl.String,
                "reason": pl.String,
            }
            if name == "sensitivity":
                schema.update(
                    {
                        "icer": pl.Float64,
                        "icer_null_reason": pl.String,
                        "varied_model_id": pl.String,
                        "target": pl.Float64,
                        "strategy": pl.String,
                        "reference": pl.String,
                        "cost": pl.Float64,
                        "qaly": pl.Float64,
                        "life_years": pl.Float64,
                        "incremental_cost": pl.Float64,
                        "incremental_qaly": pl.Float64,
                        "icer_status": pl.String,
                    }
                )
            if name == "sensitivity_performance":
                schema.update(
                    dict.fromkeys(
                        ("model_id", "calibration_reason", "validation_reason"),
                        pl.String,
                    )
                )
                schema.update(
                    dict.fromkeys(
                        (
                            "requested",
                            "theoretical_auc",
                            "calibration_achieved",
                            "validation_achieved",
                        ),
                        pl.Float64,
                    )
                )
            if name == "sensitivity_roc":
                schema.update(
                    {
                        "model_id": pl.String,
                        "point_index": pl.Int64,
                        "fpr": pl.Float64,
                        "tpr": pl.Float64,
                        "threshold": pl.Float64,
                    }
                )
            save_table(
                root,
                name,
                pl.from_dicts(rows, infer_schema_length=None, schema_overrides=schema)
                if rows
                else pl.DataFrame(schema=schema),
            )

    save()
    for scenario, record in progress.track(
        tuple(zip(scenarios, catalog, strict=True)),
        "Sensitivity analysis",
        len(scenarios),
        "scenarios",
        eta=False,
    ):
        subroot = None
        run_id = scenario.run_id
        if scenario.settings is None:
            save()
            continue
        assert run_id is not None
        with progress.context(f"Sensitivity · {scenario.label}"):
            if run_id in completed:
                status, reason, subroot = completed[run_id]
                record["reused_from"] = run_id
            else:
                raw = scenario.settings.model_dump(mode="json")
                raw["analyses"] = [
                    name for name in settings.analyses if name != "sensitivity"
                ]
                raw["study_name"] = run_id
                raw["execution"]["output_root"] = str(root / "sensitivity")
                raw["presentation"]["title"] = (
                    f"{settings.presentation.title} — {scenario.label}"
                )
                child = Study(
                    Settings.model_validate(raw),
                    prepared.source,
                    json.dumps(
                        {
                            **json.loads(prepared.overrides_json),
                            "sensitivity_scenario": scenario.record(),
                        }
                    ),
                )
                try:
                    with experiment_lock(child.settings):
                        subprepared = child.prepare(reuse=prepared)
                        subroot = subprepared.output_dir
                        result = subprepared.run(
                            _output_dir=subroot,
                            reuse_bundle=root,
                            analysis=analysis,
                            renderer=renderer,
                        )
                    subroot = result.output_dir
                    failures = [
                        f"{stage}: {item['reason']}"
                        for stage, item in read_json(
                            subroot / "metadata/stage_statuses.json"
                        ).items()
                        if item["status"] == "failed"
                    ]
                    if failures:
                        raise ValueError("; ".join(failures))
                    status, reason = "complete", None
                except Exception as exc:
                    if isinstance(exc, StageError):
                        subroot = exc.output_dir
                    status, reason = "failed", str(exc)
                    if subroot is not None:
                        refresh_manifest(subroot)
                    progress.notice(
                        f"Sensitivity scenario failed: {scenario.label}: {reason}",
                        warning=True,
                    )
                    if reporter := progress.current():
                        reporter.failure_label = None
                completed[run_id] = (status, reason, subroot)
            record.update(
                status=status,
                reason=reason,
                bundle=str(subroot.relative_to(root)) if subroot else None,
            )
            prefix = {
                key: record[key]
                for key in (
                    "scenario_id",
                    "area",
                    "label",
                    "status",
                    "reason",
                    "bundle",
                )
            }
            if subroot is not None:
                result = StudyResults(subroot)
            if subroot is not None and all(
                (subroot / "tables" / f"{name}.parquet").exists()
                for name in ("summary", "incremental_outcomes", "nmb")
            ):
                summary = result.summary().select(
                    "strategy", "cost", "qaly", "life_years"
                )
                comparisons = result.table("incremental_outcomes").join(
                    summary, on="strategy", validate="1:1"
                )
                model_id = (
                    scenario.affected_models[0]
                    if len(scenario.affected_models) == 1
                    else None
                )
                targets = [
                    change.scenario
                    for change in scenario.changes
                    if change.parameter.endswith((".target", ".theoretical_auc"))
                ]
                # Baseline remains available in its usual tables; labels for baseline settings are retained here.
                if scenario.scenario_id != "baseline":
                    outputs["sensitivity"].extend(
                        {
                            **prefix,
                            "varied_model_id": model_id,
                            "target": targets[0] if len(targets) == 1 else None,
                            **row,
                        }
                        for row in comparisons.to_dicts()
                    )
                outputs["sensitivity_nmb"].extend(
                    {**prefix, **row} for row in result.table("nmb").to_dicts()
                )
            if subroot is not None:
                for name in ("calibration", "validation"):
                    if not (subroot / "tables" / f"{name}.parquet").exists():
                        break
                else:
                    validation = {
                        row["model_id"]: row
                        for row in result.table("validation").to_dicts()
                    }
                    for row in result.table("calibration").to_dicts():
                        spec = scenario.settings.model_definition(row["model_id"])
                        requested = (
                            spec.target
                            if hasattr(spec, "target")
                            else spec.variant.requested_auc
                            if isinstance(spec, ROCDefinition) and spec.variant
                            else row["theoretical_auc"]
                        )
                        outputs["sensitivity_performance"].append(
                            {
                                **prefix,
                                "model_id": row["model_id"],
                                "requested": requested,
                                "theoretical_auc": row["theoretical_auc"],
                                "calibration_achieved": row["achieved"],
                                "validation_achieved": validation.get(
                                    row["model_id"], {}
                                ).get("achieved"),
                                "calibration_reason": row["reason"],
                                "validation_reason": validation.get(
                                    row["model_id"], {}
                                ).get("reason"),
                            }
                        )
                for kind in ("clinical_calibration", "detection_calibration"):
                    path = subroot / "metadata" / f"{kind}.json"
                    if path.exists():
                        metadata = read_json(path)
                        outputs["sensitivity_clinical_diagnostics"].append(
                            {
                                **prefix,
                                "fit": kind,
                                "diagnostics": json.dumps(
                                    {k: v for k, v in metadata.items() if k != "model"},
                                    sort_keys=True,
                                ),
                            }
                        )
                for table in ("roc_vertices", "auc_operating_points"):
                    path = subroot / "tables" / f"{table}.parquet"
                    if path.exists():
                        points = pl.read_parquet(path).select(
                            "model_id", "point_index", "fpr", "tpr", "threshold"
                        )
                        outputs["sensitivity_roc"].extend(
                            {**prefix, **row} for row in points.to_dicts()
                        )
            save()
    if any(row["status"] == "failed" for row in catalog):
        raise ValueError(
            "Some sensitivity scenarios failed; see the scenario catalog and retained child bundles"
        )


@dataclass(frozen=True)
class Study:
    settings: Settings
    source: str
    overrides_json: str

    @classmethod
    def from_config(
        cls,
        config: Settings | Mapping[str, Any],
        *,
        base_dir: str | Path | None = None,
        overrides: dict[str, Any] | None = None,
    ) -> Study:
        """Resolve typed/in-memory settings without preparation or simulation.

        Relative data paths are interpreted against ``base_dir``. The exact
        supplied and resolved configuration is recorded even without a TOML file.
        """
        raw = (
            config.model_dump(mode="json")
            if isinstance(config, Settings)
            else json.loads(json.dumps(config))
        )
        supplied = json.loads(json.dumps(raw))
        raw = Settings.model_validate(raw).model_dump(mode="json")
        if overrides:
            raw = merge_checked(raw, expand_overrides(overrides))
        directory = Path(base_dir or Path.cwd()).resolve()
        if raw["inputs"]["directory"] != "packaged":
            raw["inputs"]["directory"] = str(
                (directory / raw["inputs"]["directory"]).resolve()
            )
        for model in raw["models"].values():
            definition = model["definition"]
            for key in ("curve_path", "scores_path"):
                if key in definition:
                    definition[key] = str((directory / definition[key]).resolve())
        settings = Settings.model_validate(raw)
        snapshot = {
            "supplied_configuration": supplied,
            "run_overrides": overrides or {},
            "format": "resolved_json",
        }
        return cls(
            settings,
            json.dumps(supplied, indent=2),
            json.dumps(snapshot, sort_keys=True),
        )

    def validate(self) -> Settings:
        """Validate inputs and coverage without fitting models or drawing women."""
        inputs = load_inputs(self.settings.inputs.directory)
        validate_coverage(self.settings, inputs)
        for model_id in self.settings.models:
            definition = self.settings.model_definition(model_id)
            if isinstance(definition, ROCDefinition):
                load_roc(definition, self.settings.prediction.endpoint)
            elif isinstance(definition, EmpiricalDefinition):
                load_empirical(definition)
        return self.settings

    @classmethod
    def from_toml(
        cls, path: str | Path, *, overrides: dict[str, Any] | None = None
    ) -> Study:
        settings, snapshot = load_settings(path, overrides)
        return cls(
            settings, Path(path).read_text(), json.dumps(snapshot, sort_keys=True)
        )

    @progress.operation("Prepare study")
    def prepare(self, *, reuse: PreparedStudy | None = None) -> PreparedStudy:
        _reuse = reuse
        progress.start_step("inputs")
        progress.stage("Prepare clinical simulator")
        root = new_bundle(self.settings, self.source, json.loads(self.overrides_json))
        stage = "inputs"
        try:
            with progress.task("Check and load inputs"):
                inputs = load_inputs(self.settings.inputs.directory)
                validate_coverage(self.settings, inputs)
                save_inputs(root, self.settings)
            stage_status(root, stage, "complete")
            keys = fingerprints(self.settings)
            original_keys = fingerprints(_reuse.settings) if _reuse else {}
            if "sensitivity" in self.settings.analyses:
                announce_scenarios(expand_scenarios(self.settings))

            def reuse(
                stage: str, tables: tuple[str, ...], metadata: tuple[str, ...]
            ) -> bool:
                if _reuse is None or keys[stage] != original_keys[stage]:
                    return False
                for name in tables:
                    if not retains_table(root, name):
                        continue
                    save_table(
                        root,
                        name,
                        pl.read_parquet(
                            _reuse.output_dir / "tables" / f"{name}.parquet"
                        ),
                    )
                for name in metadata:
                    write_json(
                        root / "metadata" / f"{name}.json",
                        read_json(_reuse.output_dir / "metadata" / f"{name}.json"),
                    )
                progress.notice(f"  Reused parent {stage.replace('_', ' ')}")
                return True

            stage = "clinical_calibration"
            progress.start_step("clinical_calibration")
            if reuse(
                stage,
                ("clinical_calibration",),
                ("clinical_calibration", "uncured_survival"),
            ):
                assert _reuse is not None
                cures = _reuse.cures
                progress.finish_step("reused")
            else:
                cures = _prepare_cures(self.settings, inputs, root)
            stage_status(root, stage, "complete")
            stage = "detection_calibration"
            if self.settings.detection.mechanism == "cisnet_2018_digital":
                progress.start_step("mammography_calibration")
            if reuse(
                stage,
                ("detection_calibration", "detection_validation", "detection_curves"),
                ("detection_calibration",),
            ):
                assert _reuse is not None
                detector = _reuse.detector
                if self.settings.detection.mechanism == "cisnet_2018_digital":
                    progress.finish_step("reused")
                    progress.start_step("mammography_validation")
                    progress.finish_step("reused")
            else:
                detector = _prepare_detection(self.settings, inputs, root)
            stage_status(root, stage, "complete")
            stage = "histories"
            if (
                _reuse is not None
                and prediction_preparation(self.settings)
                == prediction_preparation(_reuse.settings)
                and self.settings.population.replications
                == _reuse.settings.population.replications
                and self.settings.population.cohort_n
                == _reuse.settings.population.cohort_n
            ) and reuse(
                stage,
                ("histories", "endpoints", "density_diagnostics"),
                ("diagnostics",),
            ):
                assert _reuse is not None
                histories = _reuse.histories
                for role, n in prediction_preparation(self.settings).counts().items():
                    if n:
                        progress.start_step(f"population_{role}")
                        progress.finish_step("reused")
            else:
                histories, diagnostics = prepare_histories(self.settings)
                with progress.task("Assemble and save prepared populations"):
                    _save_prepared_populations(root, histories, self.settings)
                    save_table(
                        root,
                        "density_diagnostics",
                        records_frame(
                            "density_diagnostics",
                            density_diagnostics(histories, self.settings, inputs),
                        ),
                    )
                write_json(
                    root / "metadata" / "diagnostics.json", {"eligibility": diagnostics}
                )
            stage_status(root, stage, "complete")
            stage = "models"
            models = _fit_models(self.settings, histories, root, _reuse=_reuse)
            stage_status(root, stage, "complete")
            refresh_manifest(root)
            return PreparedStudy(
                self.settings,
                histories,
                models,
                cures,
                detector,
                root,
                digest(
                    [
                        fingerprints(self.settings)["models"],
                        fingerprints(self.settings)["scores"],
                        fingerprints(self.settings)["clinical_calibration"],
                        fingerprints(self.settings)["detection_calibration"],
                    ]
                ),
                self.source,
                self.overrides_json,
            )
        except Exception as exc:
            stage_status(root, stage, "failed", str(exc))
            refresh_manifest(root)
            raise StageError(f"{stage} failed: {exc}", root) from exc

    @progress.operation("Run study")
    def run(
        self, *, analysis: Analysis | None = None, renderer: Renderer | None = None
    ) -> StudyResults:
        with experiment_lock(self.settings):
            prepared = self.prepare()
            return prepared.run(
                _output_dir=prepared.output_dir, analysis=analysis, renderer=renderer
            )


def _save_prepared_populations(
    root: Path, histories: tuple[History, ...], settings: Settings
) -> None:
    save_table(
        root, "histories", records_frame("histories", [h.to_dict() for h in histories])
    )
    save_table(
        root,
        "endpoints",
        records_frame(
            "endpoints",
            [
                {
                    **asdict(endpoint_for(h, settings)),
                    "role": h.role,
                    "replication": h.replication,
                }
                for h in histories
            ],
        ),
    )


@dataclass(frozen=True)
class StudyResults:
    output_dir: Path
    run_id: str = field(init=False, repr=False)

    def __post_init__(self) -> None:
        root = Path(self.output_dir).resolve()
        object.__setattr__(self, "output_dir", root)
        object.__setattr__(
            self, "run_id", read_json(root / "metadata/provenance.json")["run_id"]
        )

    def _check_identity(self) -> None:
        try:
            current_id = read_json(self.output_dir / "metadata/provenance.json")[
                "run_id"
            ]
        except (OSError, KeyError) as exc:
            raise ValueError(
                "Saved result has moved or was replaced; load its current location"
            ) from exc
        if current_id != self.run_id:
            raise ValueError(
                "Stale result handle: this experiment has been replaced; load the current result"
            )

    @classmethod
    def load(cls, output_dir: str | Path) -> StudyResults:
        root = Path(output_dir).resolve()
        verify_bundle(root)
        return cls(root)

    def table(self, name: str) -> pl.DataFrame:
        self._check_identity()
        if not name.isidentifier():
            raise ValueError("Table name must be an identifier")
        path = self.output_dir / "tables" / f"{name}.parquet"
        if not path.is_file():
            raise KeyError(
                f"Table {name!r} unavailable in this bundle. Individual artifacts require execution.artifacts='detailed' when running the simulation."
            )
        result = pl.read_parquet(path)
        self._check_identity()
        return result

    def summary(self) -> pl.DataFrame:
        return self.table("summary")

    def statuses(self) -> dict[str, Any]:
        self._check_identity()
        return read_json(self.output_dir / "metadata/stage_statuses.json")

    def configuration(self, *, portable: bool = False) -> Settings:
        """Resolved settings using the bundle's own input snapshots after relocation."""
        self._check_identity()
        raw = read_json(self.output_dir / "metadata/config.json")
        prefix = Path(".") if portable else self.output_dir
        raw["inputs"]["directory"] = str(prefix / "metadata/inputs")
        for model_id, model in raw["models"].items():
            for key, kind in (("curve_path", "roc"), ("scores_path", "empirical")):
                if key in model["definition"]:
                    model["definition"][key] = str(
                        prefix / "metadata" / kind / model_id / "source.csv"
                    )
        return Settings.model_validate(raw)

    def reanalyze(
        self,
        overrides: dict[str, Any] | None = None,
        *,
        output_root: str | Path | None = None,
    ) -> StudyResults:
        """Derive comparisons from saved numerical results without scientific work."""
        from riskonomix.reanalysis import reanalyze

        raw = self.configuration().model_dump(mode="json")
        raw = merge_checked(raw, expand_overrides(overrides or {}))
        if raw["strategy_specs"]:
            raw["strategy_specs"] = [
                s for s in raw["strategy_specs"] if s["id"] in raw["strategies"]
            ]
            used = {s["model_id"] for s in raw["strategy_specs"]}
        else:
            used = set(raw["strategies"]) - {"conventional"}
        raw["models"] = {k: v for k, v in raw["models"].items() if k in used}
        raw["execution"]["output_root"] = str(
            output_root or self.output_dir.parent / "derived"
        )
        return reanalyze(Study.from_config(raw), self.output_dir)

    def histories(self) -> pl.DataFrame:
        return self.table("histories")

    def clinical_calibration(self) -> pl.DataFrame:
        return self.table("clinical_calibration")

    def detection_calibration(self) -> pl.DataFrame:
        return self.table("detection_calibration")

    def detection_validation(self) -> pl.DataFrame:
        return self.table("detection_validation")

    def artifact_inventory(self) -> pl.DataFrame:
        self._check_identity()
        result = pl.DataFrame(
            read_json(self.output_dir / "metadata/manifest.json")["artifacts"]
        )
        self._check_identity()
        return result

    @progress.operation("Create report")
    def render_report(self, *, renderer: Renderer | None = None) -> Path | None:
        self._check_identity()
        parents = enclosing_bundles(self.output_dir)
        # A child report also refreshes its parent manifests. Lock outer bundles
        # first so a concurrent parent publication cannot move/delete its files.
        with ExitStack() as locks:
            identities = set()
            for root in [*reversed(parents), self.output_dir]:
                raw = read_json(root / "metadata/config.json")
                staged = (
                    root.parent.name == raw["study_name"]
                    and root.parent.parent.name == ".work"
                )
                output = root.parent.parent.parent if staged else root.parent
                raw["execution"]["output_root"] = str(output)
                identity = (output, raw["study_name"])
                if identity not in identities:
                    locks.enter_context(experiment_lock(Settings.model_validate(raw)))
                    identities.add(identity)
            self._check_identity()
            return self._render_report(renderer=renderer)

    def _render_report(self, *, renderer: Renderer | None = None) -> Path | None:
        self._check_identity()
        progress.output(self.output_dir)
        progress.start_step("presentation")
        progress.stage("Create report")
        parents = enclosing_bundles(self.output_dir)
        try:
            from riskonomix.report import render_report

            path = (renderer or render_report)(self.output_dir)
            stage_status(self.output_dir, "presentation", "complete")
            return path
        except Exception as exc:
            progress.notice(
                f"Report generation failed: {exc}. Numerical results remain saved.",
                warning=True,
            )
            stage_status(self.output_dir, "presentation", "failed", str(exc))
            if reporter := progress.current():
                reporter.failure_label = None
            return None
        finally:
            progress.start_step("finalization")
            progress.stage("Finalize saved artifacts")
            with progress.task("Finalize bundle schemas and hashes"):
                refresh_manifest(self.output_dir)
                for parent in parents:
                    refresh_manifest(parent)
