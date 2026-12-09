"""Strict analysis of saved outcomes: no preparation, simulation or price sampling.

Unchanged artifacts are independently copied (copy-on-write when supported).
Selected rows are losslessly compressed; the source bundle remains recoverable.
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import polars as pl

from riskonomix import _progress as progress
from riskonomix.config import AUCDefinition, Settings
from riskonomix.economics import (
    analyze_outcomes,
    analyze_replications,
    calculate_ceac,
    ceac_wtp_grid,
)
from riskonomix.inputs import input_hashes
from riskonomix.persistence import (
    code_digest,
    digest,
    file_digest,
    new_bundle,
    read_json,
    refresh_manifest,
    save_table,
    stage_status,
    verify_bundle,
    write_json,
)
from riskonomix.preparation import prediction_preparation
from riskonomix.publication import experiment_lock, publish_bundle
from riskonomix.sensitivity import expand_scenarios

if TYPE_CHECKING:
    from riskonomix.study import Study, StudyResults


def _clone(source: Path, target: Path) -> bool:
    if sys.platform != "darwin":
        return False
    clone = ctypes.CDLL(None, use_errno=True).clonefile
    clone.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int)
    clone.restype = ctypes.c_int
    return clone(os.fsencode(source), os.fsencode(target), 0) == 0


def _copy(source, target):
    source, target = Path(source), Path(target)
    if not _clone(source, target):
        shutil.copy2(source, target)
    return str(target)


def _compatible(settings: Settings, source: Path) -> None:
    saved = read_json(source / "metadata/config.json")
    proposed = settings.model_dump(mode="json")
    if saved["execution"]["artifacts"] != settings.execution.artifacts:
        raise ValueError("Reanalysis cannot change artifact retention")
    if not set(settings.strategies).issubset(saved["strategies"]):
        raise ValueError("Reanalysis cannot add unsimulated strategies")
    for value in (saved, proposed):
        value["models"] = {k: value["models"][k] for k in settings.models}
        value["strategy_specs"] = [
            s for s in value["strategy_specs"] if s["id"] in settings.strategies
        ]
        value["inputs"].pop("directory")
        for model in value["models"].values():
            model["definition"].pop("curve_path", None)
            model["definition"].pop("scores_path", None)
        # Selected definitions already contain their effective shape and occult settings.
        defaults = value["prediction"].pop("auc_defaults")
        if any(
            model["definition"].get("roc_family", {}).get("kind")
            in {"proper_binormal", "bilogistic"}
            for model in value["models"].values()
        ):
            value["prediction"]["population_solver"] = {
                key: defaults[key]
                for key in ("solver_iterations", "population_auc_tolerance")
            }
        for key in ("study_name", "strategies", "reference"):
            value.pop(key)
        value["execution"] = {"seed": value["execution"]["seed"]}
        # Score-bin settings affect saved diagnostics, so retain that setting.
        value["presentation"] = {
            "score_distribution_bins": value["presentation"]["score_distribution_bins"]
        }
        for key in ("willingness_to_pay", "confidence_level"):
            value["economics"].pop(key)
        value["psa"].pop("ceac_points")
    if saved != proposed:
        changed = [k for k in proposed if saved.get(k) != proposed[k]]
        raise ValueError(f"Incompatible reanalysis settings: {', '.join(changed)}")
    provenance = read_json(source / "metadata/provenance.json")
    for name in (
        "clinical.py",
        "inputs.py",
        "treatment.py",
        "detection.py",
        "density.py",
        "economics.py",
        "prediction.py",
        *(
            ("auc.py",)
            if any(
                isinstance(model.definition, AUCDefinition)
                for _, model in settings.models.root
            )
            else ()
        ),
        "empirical.py",
        "allocation.py",
        "allocation_diagnostics.py",
        "covariates.py",
        "roc.py",
        "score_scale.py",
        "randomness.py",
        "study.py",
        "data/assumptions.json",
    ):
        if provenance["source_hashes"].get(name) != code_digest(name):
            raise ValueError(f"Reanalysis scientific implementation changed: {name}")
    if input_hashes(settings.inputs.directory) != provenance["input_hashes"]:
        raise ValueError("Reanalysis processed inputs changed")
    for key, model in settings.models.root:
        spec = model.definition
        directory = "empirical" if spec.generator == "empirical_scores" else "roc"
        path = getattr(spec, "scores_path", None) or getattr(spec, "curve_path", None)
        if path is not None and file_digest(Path(path)) != file_digest(
            source / "metadata" / directory / key / "source.csv"
        ):
            raise ValueError(f"Reanalysis model input changed: {key}")
    statuses = read_json(source / "metadata/stage_statuses.json")
    required = (
        "inputs",
        "histories",
        "models",
        "predictions",
        "clinical",
        "valuation",
        *settings.analyses,
    )
    if any(statuses.get(s, {}).get("status") != "complete" for s in required):
        raise ValueError("Reanalysis requires completed source stages and analyses")
    required_tables = (
        ("economic_totals", "replication_outcomes", "summary", "cutoff_audit")
        if settings.execution.artifacts == "standard"
        else (
            "histories",
            "predictions",
            "clinical_outcomes",
            "patient_outcomes",
            "valued_events",
            "valued_intervals",
            "cutoff_audit",
        )
    )
    for name in required_tables:
        if not (source / "tables" / f"{name}.parquet").is_file():
            raise ValueError(f"Missing reanalysis artifact: {name}")
    if "valuation_psa" in settings.analyses:
        for name in ("psa_draws", "psa_strategy_outcomes", "psa_summary"):
            if not (source / "tables" / f"{name}.parquet").is_file():
                raise ValueError(f"Missing reanalysis artifact: {name}")
        draws = pl.read_parquet(source / "tables/psa_draws.parquet")
        outcomes = pl.read_parquet(source / "tables/psa_strategy_outcomes.parquet")
        if len(draws) != settings.psa.draws or draws["draw"].n_unique() != len(draws):
            raise ValueError("Missing or duplicate saved price draws")
        for key in settings.strategies:
            selected = outcomes.filter(pl.col("strategy") == key)
            if len(selected) != len(draws) or set(selected["draw"]) != set(
                draws["draw"]
            ):
                raise ValueError(f"Missing saved PSA outcomes: {key}")
        if not np.isfinite(outcomes.select("cost", "qaly").to_numpy()).all():
            raise ValueError("Nonfinite saved PSA outcomes")


def _selected(path: Path, settings: Settings) -> pl.LazyFrame | None:
    schema = pl.read_parquet_schema(path)
    column = (
        "strategy"
        if "strategy" in schema
        else "model_id"
        if "model_id" in schema
        else None
    )
    if column is None and "role" not in schema:
        return None
    frame = pl.scan_parquet(path)
    if column is not None:
        frame = frame.filter(
            pl.col(column).is_in(
                tuple(settings.models) if column == "model_id" else settings.strategies
            )
        )
    if "role" in schema:
        plan = prediction_preparation(settings)
        keep = pl.col("role") == "evaluation"
        for role, models in (
            ("calibration", plan.calibration_models),
            ("validation", plan.validation_models),
        ):
            if models:
                condition = pl.col("role") == role
                if "model_id" in schema:
                    condition &= pl.col("model_id").is_in(models)
                keep |= condition
        frame = frame.filter(keep)
    return frame


def _storage_check(
    source: Path, output: Path, jobs: list[tuple[Path, Settings]]
) -> dict:
    """Estimate lossless rewrites with a 2× margin, plus copies and scratch space."""
    output.mkdir(parents=True, exist_ok=True)
    total = sum(p.stat().st_size for p in source.rglob("*") if p.is_file())
    estimate = 0
    largest = 0
    with tempfile.TemporaryDirectory(prefix=".reanalysis-space-", dir=output) as tmp:
        probe = Path(tmp) / "probe"
        probe.write_bytes(b"copy-on-write probe")
        cloning = _clone(source / "metadata/provenance.json", Path(tmp) / "clone")
        for root, settings in jobs:
            for path in (root / "tables").glob("*.parquet"):
                frame = _selected(path, settings)
                if frame is None:
                    continue
                n = frame.select(pl.len()).collect().item()
                sample = frame.head(100_000).collect()
                sample.write_parquet(probe, compression="zstd")
                estimated = int(probe.stat().st_size * max(1, n / max(1, len(sample))))
                estimate += estimated * 2
                largest = max(largest, path.stat().st_size)
    required = (
        estimate
        + largest
        + (32 * 1024**2 if jobs[0][1].execution.artifacts == "standard" else 1024**3)
        + (0 if cloning else total * 2)
    )
    free = shutil.disk_usage(output).free
    record = {
        "source_bytes": total,
        "estimated_required_bytes": required,
        "free_bytes": free,
        "copy_on_write": cloning,
    }
    progress.notice(
        f"Reanalysis storage: estimated {required / 1024**3:.2f} GiB; {free / 1024**3:.2f} GiB free; copy-on-write {cloning}"
    )
    if required > free:
        raise ValueError(
            "Insufficient storage for preserved source and derived reanalysis"
        )
    return record


def _saved_psa(settings: Settings, root: Path) -> None:
    outcomes = pl.read_parquet(root / "tables/psa_strategy_outcomes.parquet").select(
        "draw", "strategy", "cost", "qaly"
    )
    reference = outcomes.filter(pl.col("strategy") == settings.reference).select(
        "draw",
        pl.col("cost").alias("reference_cost"),
        pl.col("qaly").alias("reference_qaly"),
    )
    outcomes = (
        outcomes.join(reference, on="draw", validate="m:1", maintain_order="left")
        .with_columns(
            (pl.col("cost") - pl.col("reference_cost")).alias("incremental_cost"),
            (pl.col("qaly") - pl.col("reference_qaly")).alias("incremental_qaly"),
        )
        .drop("reference_cost", "reference_qaly")
    )
    # Preserve the source's exact price coefficients, changing only the reference.
    old = pl.read_parquet(root / "tables/psa_summary.parquet")
    coefficient = "incremental_prediction_cost_multiplier_coefficient"
    ref = old.filter(pl.col("strategy") == settings.reference)[coefficient][0]
    rows = []
    for row in old.to_dicts():
        selected = outcomes.filter(pl.col("strategy") == row["strategy"])
        difference = row[coefficient] - ref
        rows.append(
            {
                **row,
                "reference": settings.reference,
                "mean_cost": selected["cost"].mean(),
                "mean_incremental_cost": selected["incremental_cost"].mean(),
                "incremental_cost_p025": selected["incremental_cost"].quantile(
                    0.025, interpolation="linear"
                ),
                "incremental_cost_p975": selected["incremental_cost"].quantile(
                    0.975, interpolation="linear"
                ),
                "prediction_price_cancels": bool(
                    np.isclose(difference, 0, rtol=0, atol=1e-12)
                ),
                coefficient: difference,
            }
        )
    save_table(root, "psa_strategy_outcomes", outcomes)
    save_table(root, "psa_summary", pl.from_dicts(rows))
    save_table(
        root,
        "ceac",
        calculate_ceac(
            outcomes,
            ceac_wtp_grid(
                settings.economics.willingness_to_pay, settings.psa.ceac_points
            ),
        ),
    )
    stage_status(root, "valuation_psa", "complete")


def _derive(
    study: Study,
    settings: Settings,
    source: Path,
    root: Path,
    *,
    wtp: list[float] | None = None,
) -> None:
    """Copy one bundle's artifacts, filter selected models, then analyze."""
    generated = {
        "config.json",
        "config_source.toml",
        "overrides.json",
        "provenance.json",
        "preparation.json",
        "manifest.json",
        "schemas.json",
        "stage_statuses.json",
    }
    for path in (source / "metadata").rglob("*"):
        relative = path.relative_to(source / "metadata")
        if (
            not path.is_file()
            or relative.parts[0] == "configuration"
            or relative.name in generated
        ):
            continue
        if (
            relative.parts[0] in {"roc", "empirical", "scalar"}
            and relative.parts[1] not in settings.models
        ):
            continue
        target = root / "metadata" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            target.unlink()
        _copy(path, target)
    for path in (source / "tables").glob("*.parquet"):
        target = root / "tables" / path.name
        frame = _selected(path, settings)
        if frame is None:
            _copy(path, target)
        else:
            temporary = target.with_suffix(".tmp")
            frame.sink_parquet(temporary, compression="zstd", maintain_order=True)
            temporary.replace(target)
    for name in ("models", "score_scales"):
        path = root / "metadata" / f"{name}.json"
        if path.exists():
            write_json(
                path, [r for r in read_json(path) if r["model_id"] in settings.models]
            )
    diagnostics_path = root / "metadata/diagnostics.json"
    if diagnostics_path.exists():
        diagnostics = read_json(diagnostics_path)
        required = prediction_preparation(settings).counts()
        diagnostics["eligibility"] = {
            key: row
            for key, row in diagnostics.get("eligibility", {}).items()
            if required.get(key.split(":")[0], 0)
        }
        write_json(diagnostics_path, diagnostics)
    original = read_json(source / "metadata/provenance.json")
    provenance = read_json(root / "metadata/provenance.json")
    provenance["input_hashes"] = original["input_hashes"]
    provenance["reanalysis"] = {
        "source_bundle": str(source),
        "source_manifest_sha256": file_digest(source / "metadata/manifest.json"),
        "source_provenance": original,
        "retained_strategies": list(settings.strategies),
        "reused": "Saved replication outcomes, aggregate diagnostics and price outcomes; no simulation or sampling"
        if settings.execution.artifacts == "standard"
        else "Saved histories, predictions, clinical ledgers, patient outcomes and price draws; no simulation or sampling",
    }
    provenance["fingerprints"] = {
        "reanalysis": digest(
            {
                "source": provenance["reanalysis"]["source_manifest_sha256"],
                "settings": settings.model_dump(mode="json"),
                "code": {
                    name: code_digest(name)
                    for name in (
                        "reanalysis.py",
                        "economics.py",
                    )
                },
            }
        )
    }
    write_json(root / "metadata/provenance.json", provenance)
    statuses = read_json(source / "metadata/stage_statuses.json")
    statuses.pop("presentation", None)
    write_json(root / "metadata/stage_statuses.json", statuses)
    if settings.execution.artifacts == "standard":
        tables = analyze_replications(
            pl.read_parquet(root / "tables/replication_outcomes.parquet"),
            pl.read_parquet(root / "tables/economic_totals.parquet"),
            settings.reference,
            wtp if wtp is not None else list(settings.economics.willingness_to_pay),
            confidence_level=settings.economics.confidence_level,
        )
    else:
        tables = analyze_outcomes(
            pl.read_parquet(root / "tables/patient_outcomes.parquet"),
            settings.reference,
            wtp if wtp is not None else list(settings.economics.willingness_to_pay),
            confidence_level=settings.economics.confidence_level,
        )
    for name, frame in tables.items():
        save_table(root, name, frame)
    if "valuation_psa" in settings.analyses:
        _saved_psa(settings, root)
    stage_status(root, "analysis", "not_requested")


def _sensitivity(root: Path, catalog: list[dict]) -> None:
    for name, original in (
        ("sensitivity", "incremental_outcomes"),
        ("sensitivity_nmb", "nmb"),
    ):
        saved = pl.read_parquet(root / "tables" / f"{name}.parquet")
        frames = []
        for record in catalog:
            rows = saved.filter(pl.col("scenario_id") == record["scenario_id"])
            if rows.is_empty():
                continue
            child = root / record["bundle"]
            updated = pl.read_parquet(child / "tables" / f"{original}.parquet")
            if name == "sensitivity":
                updated = updated.join(
                    pl.read_parquet(child / "tables/summary.parquet").select(
                        "strategy", "cost", "qaly", "life_years"
                    ),
                    on="strategy",
                    validate="1:1",
                )
            keys = ["strategy", "wtp"] if name == "sensitivity_nmb" else ["strategy"]
            prefix = rows.drop(
                [k for k in updated.columns if k in rows.columns and k not in keys]
            )
            frames.append(
                prefix.join(updated, on=keys, validate="1:1").select(saved.columns)
            )
        save_table(root, name, pl.concat(frames) if frames else saved.clear())
    stage_status(root, "sensitivity", "complete")


@progress.operation("Reanalyze saved results")
def reanalyze(study: Study, bundle: str | Path) -> StudyResults:
    from riskonomix.study import StageError, StudyResults

    settings = study.settings
    source = Path(bundle).resolve()
    output = Path(settings.execution.output_root).resolve()
    if output.is_relative_to(source):
        raise ValueError("Reanalysis output cannot be inside its source bundle")
    with experiment_lock(settings):
        verify_bundle(source)
        if read_json(source / "metadata/provenance.json").get("application"):
            raise ValueError(
                "This bundle has application-owned analysis; reanalyze through its application"
            )
        _compatible(settings, source)
        jobs = [(source, settings)]
        catalog = []
        if "sensitivity" in settings.analyses:
            catalog = read_json(source / "metadata/sensitivity_catalog.json")
            scenarios = expand_scenarios(settings)
            if {s.scenario_id for s in scenarios} != {
                r["scenario_id"] for r in catalog
            }:
                raise ValueError("Reanalysis sensitivity selection changed")
            by_id = {s.scenario_id: s for s in scenarios}
            seen = {source}
            for record in catalog:
                if record["status"] != "complete":
                    raise ValueError(
                        "Reanalysis requires all sensitivity children completed"
                    )
                child = (source / record["bundle"]).resolve()
                if not child.is_relative_to(source):
                    raise ValueError("Sensitivity source escapes its bundle")
                scenario = by_id[record["scenario_id"]]
                if scenario.run_id != record["run_id"] or scenario.settings is None:
                    raise ValueError("Reanalysis sensitivity scenario changed")
                if child in seen:
                    continue
                seen.add(child)
                raw = scenario.settings.model_dump(mode="json")
                raw["analyses"] = [a for a in settings.analyses if a != "sensitivity"]
                raw["study_name"] = record["run_id"]
                raw["presentation"]["title"] = (
                    f"{settings.presentation.title} — {record['label']}"
                )
                child_settings = Settings.model_validate(raw)
                _compatible(child_settings, child)
                jobs.append((child, child_settings))
        storage = _storage_check(source, output, jobs)
        # Independent snapshot: publication may remove the previous destination.
        preserved = (
            output
            / ".reanalysis_sources"
            / settings.study_name
            / read_json(source / "metadata/provenance.json")["run_id"]
        )
        if not preserved.exists():
            preserved.parent.mkdir(parents=True, exist_ok=True)
            temporary = preserved.with_name(preserved.name + ".tmp")
            if temporary.exists():
                raise ValueError(f"Incomplete source preservation exists: {temporary}")
            shutil.copytree(source, temporary, copy_function=_copy)
            verify_bundle(temporary)
            temporary.rename(preserved)
        elif file_digest(preserved / "metadata/manifest.json") != file_digest(
            source / "metadata/manifest.json"
        ):
            raise ValueError("Preserved source identity conflicts with current bundle")
        else:
            verify_bundle(preserved)
        progress.notice(f"Preserved source: {preserved}")
        overrides = json.loads(study.overrides_json)
        root = new_bundle(settings, study.source, overrides)
        try:
            write_json(root / "metadata/reanalysis_storage.json", storage)
            children = []
            for old, selected in jobs:
                relative = old.relative_to(source)
                old = preserved / relative
                if relative == Path("."):
                    target = root
                else:
                    raw = selected.model_dump(mode="json")
                    raw["execution"]["output_root"] = str((root / relative).parent)
                    selected = Settings.model_validate(raw)
                    staged = new_bundle(selected, study.source, overrides)
                    target = root / relative
                    staged.rename(target)
                    children.append((target, selected))
                progress.notice(f"Reanalyze {relative}")
                _derive(study, selected, old, target)
                refresh_manifest(target)
            if catalog:
                _sensitivity(root, catalog)
            # All numerical artifacts precede any rendering.
            stage_status(root, "reanalysis", "complete")
            refresh_manifest(root)
            if settings.presentation.render:
                progress.start_step("presentation")
            for target, selected in [*children, (root, settings)]:
                if selected.presentation.render:
                    from riskonomix.report import render_report

                    # The parent writer owns the whole staged tree; refresh its
                    # inventory once after children rather than between renders.
                    render_report(target)
                    stage_status(target, "presentation", "complete")
                    refresh_manifest(target)
                else:
                    stage_status(target, "presentation", "not_requested")
                    refresh_manifest(target)
            refresh_manifest(root)
            progress.start_step("finalization")
            return StudyResults(publish_bundle(root, settings))
        except Exception as exc:
            stage_status(root, "reanalysis", "failed", str(exc))
            refresh_manifest(root)
            raise StageError(f"Reanalysis failed: {exc}", root) from exc


check_compatible = _compatible
check_storage = _storage_check
derive_bundle = _derive
rebuild_sensitivity = _sensitivity
copy_artifact = _copy
