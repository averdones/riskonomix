"""Portable numerical bundles and content-checked, optional stage caches."""

from __future__ import annotations

import gzip
import hashlib
import json
import platform
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from importlib.metadata import version
from importlib.resources import files
from pathlib import Path
from typing import Any

import polars as pl

from riskonomix import _progress as progress
from riskonomix.config import (
    AUCDefinition,
    EmpiricalDefinition,
    ROCDefinition,
    ScalarSpecification,
    Settings,
    canonical,
)
from riskonomix.empirical import input_metadata as empirical_input_metadata
from riskonomix.empirical import load_empirical
from riskonomix.inputs import input_hashes, input_snapshot, load_inputs
from riskonomix.prediction import metric_specification
from riskonomix.preparation import prediction_preparation
from riskonomix.roc import curve_csv, input_metadata, load_roc

BUNDLE_SCHEMA_VERSION = 22
DETAILED_TABLES = frozenset(
    {
        "histories",
        "endpoints",
        "predictions",
        "clinical_events",
        "clinical_outcomes",
        "resource_events",
        "health_intervals",
        "harms",
        "patient_outcomes",
        "valued_events",
        "valued_intervals",
    }
)


def retains_table(root: Path, name: str) -> bool:
    config = root / "metadata/config.json"
    return (
        name not in DETAILED_TABLES
        or not config.exists()
        or read_json(config)["execution"].get("artifacts", "detailed") == "detailed"
    )


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def file_digest(path: Path) -> str:
    h = hashlib.sha256()
    with progress.task(
        f"Hash {path.name}", path.stat().st_size, "bytes", log=False
    ) as active:
        with path.open("rb") as stream:
            while block := stream.read(1024 * 1024):
                h.update(block)
                active.update(len(block))
    return h.hexdigest()


def code_digest(*names: str) -> str:
    root = files("riskonomix")
    h = hashlib.sha256()
    for name in names:
        h.update(root.joinpath(name).read_bytes())
    return h.hexdigest()


def model_fingerprint(settings: Settings, model_id: str, histories: str) -> str:
    """Only this model's selected definition, draws and measurement dependencies."""
    definition = settings.model_definition(model_id)
    prediction = settings.prediction.model_dump(mode="json")
    prediction.pop("age_density_allocation")
    defaults = prediction.pop("auc_defaults")
    if isinstance(definition, AUCDefinition) and definition.construction == "analytic":
        for key in (
            "coefficient_lower",
            "coefficient_upper",
            "coefficient_width_tolerance",
            "fit_tolerance",
            "max_iterations",
        ):
            prediction.pop(key)
        if definition.roc_family.kind in {"proper_binormal", "bilogistic"}:
            prediction["population_solver"] = {
                key: defaults[key]
                for key in ("population_auc_tolerance", "solver_iterations")
            }
    if isinstance(definition, (ROCDefinition, EmpiricalDefinition)):
        prediction = {
            key: prediction[key]
            for key in (
                "endpoint",
                "horizon_years",
                "occult_score_policy",
                "cindex_score_tie_tolerance",
                "bootstrap_samples",
                "confidence_level",
            )
        }
    return digest(
        {
            "histories": histories
            if definition.generator == "gaussian_cindex"
            else None,
            "calibration_n": settings.population.calibration_n
            if definition.generator == "gaussian_cindex"
            else None,
            "validation_n": settings.population.validation_n
            if definition.generator == "gaussian_cindex"
            else None,
            "model_id": model_id,
            "noise_identity": settings.models[model_id].noise_identity,
            "draw_group": settings.models[model_id].draw_group,
            "residual_draw_group": settings.models[model_id].residual_draw_group,
            "definition": (
                {
                    "generator": definition.generator,
                    "target": definition.target,
                    "construction": definition.construction,
                    **(
                        {
                            "roc_family": definition.roc_family.model_dump(),
                            "occult_scores": definition.occult_scores.model_dump(),
                        }
                        if isinstance(definition, AUCDefinition)
                        else {}
                    ),
                }
                if isinstance(definition, ScalarSpecification)
                else definition.model_dump(
                    mode="json",
                    exclude={"label", "curve_path", "scores_path", "score_scale"},
                )
            ),
            "prediction": prediction,
            "roc_input": load_roc(definition, settings.prediction.endpoint).fingerprint
            if isinstance(definition, ROCDefinition)
            else None,
            "empirical_input": load_empirical(definition).fingerprint
            if isinstance(definition, EmpiricalDefinition)
            else None,
            "code": code_digest("prediction.py", "concordance.py", "empirical.py")
            if isinstance(definition, EmpiricalDefinition)
            else code_digest("prediction.py", "concordance.py", "roc.py")
            if isinstance(definition, ROCDefinition)
            else code_digest("prediction.py", "concordance.py", "auc.py")
            if isinstance(definition, AUCDefinition)
            else code_digest("prediction.py", "concordance.py"),
            "metric": metric_specification(
                definition.generator, settings.prediction.cindex_score_tie_tolerance
            ),
            "secondary_metric": metric_specification(
                "gaussian_cindex", settings.prediction.cindex_score_tie_tolerance
            )
            if isinstance(definition, ROCDefinition)
            else None,
        }
    )


def _ordering_effects(settings: Settings, model_id: str) -> dict | None:
    if model_id == "conventional":
        return None
    effects = settings.models[model_id].covariate_effects
    if effects is None:
        return None
    # File hashes and intercepts are evidence, not within-class ordering inputs.
    return effects.model_dump(
        mode="json",
        exclude={
            "source_sha256": True,
            "case": {"intercept"},
            "control": {"intercept"},
        },
    )


def fingerprints(settings: Settings) -> dict[str, str]:
    s = settings.model_dump(mode="json")
    hashes = input_hashes(settings.inputs.directory)
    clinical_inputs = {
        name: hashes[f"{name}.csv"]
        for name in ("apc", "mortality", "symptoms", "subtypes", "survival_erher2")
    }
    density_inputs = (
        {
            name: hashes[f"{name}.csv"]
            for name in (
                "density_prevalence",
                "density_relative_risk",
                "density_transitions",
            )
        }
        if settings.density.enabled
        else {}
    )
    runtime = {name: version(name) for name in ("riskonomix", "numpy", "scipy")}
    table_runtime = {
        "polars": version("polars"),
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "code": code_digest("tables.py", "persistence.py"),
    }
    clinical_calibration = digest(
        {
            "tables": {
                **clinical_inputs,
                **{
                    k: v
                    for k, v in density_inputs.items()
                    if k != "density_transitions"
                },
            },
            "density": s["density"],
            "rules": {k: v for k, v in s["inputs"].items() if k != "directory"},
            "population": {
                k: s["population"][k]
                for k in (
                    "preparation_age",
                    "entry_age",
                    "entry_year",
                    "entry_month",
                    "maximum_age",
                )
            },
            "disease": s["disease"],
            "survival_preparation": s["survival_preparation"],
            "treatment": s["treatment"],
            "fitting": s["clinical_calibration"],
            "seed": settings.execution.seed,
            "code": code_digest(
                "inputs.py",
                "clinical.py",
                "survival_model.py",
                "treatment.py",
                "randomness.py",
                "density.py",
            ),
            "runtime": runtime,
            "python": list(sys.version_info[:3]),
        }
    )
    detection_calibration = digest(
        {
            "tables": {
                **clinical_inputs,
                **density_inputs,
                **{
                    name: hashes[f"{name}.csv"]
                    for name in (
                        "screening",
                        "density_mammography"
                        if settings.density.enabled
                        else "mammography_performance",
                    )
                },
            },
            "rules": {k: v for k, v in s["inputs"].items() if k != "directory"},
            "disease": s["disease"],
            "survival_preparation": s["survival_preparation"],
            "fitting": s["detection_calibration"],
            "mechanism": s["detection"]["mechanism"],
            "density": s["density"],
            "cohort": [
                s["population"][k] for k in ("entry_age", "entry_year", "entry_month")
            ],
            "seed": settings.execution.seed,
            "code": code_digest(
                "inputs.py",
                "clinical.py",
                "survival_model.py",
                "detection.py",
                "randomness.py",
                "density.py",
            ),
            "runtime": runtime,
            "python": list(sys.version_info[:3]),
        }
    )
    histories = digest(
        {
            "population": {
                k: v
                for k, v in s["population"].items()
                if k
                not in {"calibration_n", "validation_n", "cohort_n", "replications"}
            },
            "disease": s["disease"],
            "survival_preparation": s["survival_preparation"],
            "tables": {**clinical_inputs, **density_inputs},
            "density": s["density"],
            "input_rules": {k: v for k, v in s["inputs"].items() if k != "directory"},
            "seed": settings.execution.seed,
            "code": code_digest(
                "clinical.py",
                "survival_model.py",
                "inputs.py",
                "randomness.py",
                "density.py",
            ),
            "orchestration_code": code_digest("study.py"),
            "table_runtime": table_runtime,
            "runtime": runtime,
            "python": list(sys.version_info[:3]),
        }
    )
    models = digest(
        {key: model_fingerprint(settings, key, histories) for key in settings.models}
    )
    allocation = settings.prediction.age_density_allocation
    scores = digest(
        {
            "models": models,
            "histories": histories,
            "preparation": prediction_preparation(settings).to_dict(),
            "evaluation_layout": [
                settings.population.replications,
                settings.population.cohort_n,
            ],
            "covariate_effects": {
                key: _ordering_effects(settings, key) for key in settings.models
            },
            "covariate_allocation_code": code_digest(
                "allocation.py", "allocation_diagnostics.py"
            ),
            "score_scales": {
                key: settings.model_definition(key).score_scale.model_dump(mode="json")
                for key in settings.models
            },
            "score_scale_code": code_digest("score_scale.py"),
            "score_distribution_bins": settings.presentation.score_distribution_bins,
            "allocation": allocation.model_dump(mode="json")
            if allocation.enabled
            else {"enabled": False},
            "allocation_code": code_digest("allocation.py", "allocation_diagnostics.py")
            if allocation.enabled
            else None,
        }
    )
    predictions = digest(
        {
            "scores": scores,
            "cutoffs": {
                s: settings.strategy_policy(s).cutoff_specification
                for s in settings.strategies
            },
        }
    )
    branch_common = {
        "histories": histories,
        "screening": settings.screening.model_dump(
            exclude={"cutoff_mode", "percentiles", "hard_cutoffs"}
        ),
        "detection": s["detection"],
        "treatment": s["treatment"],
        "clinical_calibration": clinical_calibration,
        "detection_calibration": detection_calibration,
        "screen_tables": {
            name: hashes[f"{name}.csv"] for name in ("screening", "specificity")
        },
        "harm_durations": [
            settings.economics.screening_harm_years,
            settings.economics.diagnostic_harm_years,
        ],
    }
    branch_keys = {}
    for strategy in settings.strategies:
        model_id = settings.strategy_model(strategy)
        policy = settings.strategy_policy(strategy)
        branch_keys[strategy] = digest(
            {
                **branch_common,
                "screening": policy.model_dump(
                    exclude={"cutoff_mode", "percentiles", "hard_cutoffs"}
                ),
                "cutoffs": policy.cutoff_specification if model_id else None,
                "strategy": strategy,
                "model": model_fingerprint(settings, model_id, histories)
                if model_id
                else None,
                "score_scale": settings.model_definition(
                    model_id
                ).score_scale.model_dump(mode="json")
                if model_id
                else None,
                "covariate_effects": _ordering_effects(settings, model_id)
                if model_id
                else None,
                "allocation": allocation.model_dump(mode="json")
                if allocation.enabled and model_id
                else None,
                "score_code": code_digest(
                    "score_scale.py", "allocation.py", "allocation_diagnostics.py"
                ),
            }
        )
    branches = digest(branch_keys)
    valuation = digest(
        {
            "branches": branches,
            "economics": s["economics"],
            "prediction_prices": {
                k: settings.economics.prediction_cost if cost is None else cost
                for k in settings.models
                for cost in (settings.models[k].prediction_cost,)
            },
            "reference": settings.reference,
            "code": code_digest("economics.py"),
            "table_runtime": table_runtime,
        }
    )
    presentation = digest(
        {
            "valuation": valuation,
            "presentation": s["presentation"],
            "model_labels": {
                k: settings.model_definition(k).label for k in settings.models
            },
            "scalar_sources": {
                k: settings.model_definition(k).model_dump(mode="json")
                for k in settings.models
                if isinstance(settings.model_definition(k), ScalarSpecification)
            },
            "analyses": s["analyses"],
            "psa": s["psa"],
            "sensitivity": s["sensitivity"],
            "code": code_digest("report.py", "templates/report.html.j2"),
        }
    )
    return {
        "clinical_calibration": clinical_calibration,
        "detection_calibration": detection_calibration,
        "histories": histories,
        "models": models,
        "scores": scores,
        "predictions": predictions,
        "branches": branches,
        "valuation": valuation,
        "presentation": presentation,
        **{f"branch:{strategy}": key for strategy, key in branch_keys.items()},
    }


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(
        json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n"
    )
    temporary.replace(path)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text())


def repository_provenance(package: str | None = None) -> dict[str, Any] | None:
    """Describe the checkout containing this package, never the caller's cwd."""
    root = (
        Path(__file__).resolve().parents[2]
        if package is None
        else Path(str(files(package))).resolve().parents[1]
    )
    if not (root / ".git").exists():
        return None

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        ).stdout.strip()

    try:
        if Path(git("rev-parse", "--show-toplevel")).resolve() != root:
            return None
        lockfile = root / "uv.lock"
        return {
            "commit": git("rev-parse", "HEAD"),
            "tags": sorted(git("tag", "--points-at", "HEAD").splitlines()),
            "dirty": bool(git("status", "--porcelain", "--untracked-files=normal")),
            "uv_lock_sha256": file_digest(lockfile) if lockfile.is_file() else None,
        }
    except OSError, subprocess.SubprocessError:
        # Wheels, source exports and Git-less environments still save package
        # versions and source hashes; they must not claim a verified commit.
        return None


def new_bundle(settings: Settings, source: str, overrides: dict[str, Any]) -> Path:
    run_id = (
        datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ") + "_" + uuid.uuid4().hex[:8]
    )
    root = (
        Path(settings.execution.output_root).resolve()
        / ".work"
        / settings.study_name
        / run_id
    )
    root.mkdir(parents=True, exist_ok=False)
    (root / "tables").mkdir()
    (root / "figures").mkdir()
    (root / "metadata").mkdir()
    progress.output(root)
    write_json(root / "metadata" / "config.json", settings.model_dump(mode="json"))
    source_suffix = "json" if overrides.get("format") == "resolved_json" else "toml"
    (root / "metadata" / f"config_source.{source_suffix}").write_text(source)
    write_json(
        root / "metadata/storage.json",
        {
            "mode": settings.execution.artifacts,
            "individual_tables_retained": settings.execution.artifacts == "detailed",
            "excluded_tables": sorted(DETAILED_TABLES)
            if settings.execution.artifacts == "standard"
            else [],
        },
    )
    write_json(root / "metadata" / "overrides.json", overrides)
    sources = overrides.get("sources", {})
    for name in ("experiment", "defaults"):
        if name in sources:
            target = root / "metadata" / "configuration" / f"{name}.toml"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(sources[name]["content"])
    for model_id, record in sources.get("models", {}).items():
        if model_id not in settings.models:
            raise ValueError("Configuration snapshot contains an unselected model")
        target = (
            root / "metadata" / "configuration" / "models" / model_id / "model.toml"
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(record["content"])
        for field, filename in (
            ("score_scale", "score_scale.toml"),
            ("source_metadata", "source_metadata.json"),
            ("covariate_parameters", "covariate_parameters.csv"),
            ("covariate_diagnostics", "covariate_diagnostics.json"),
        ):
            if field in record:
                (target.parent / filename).write_text(record[field]["content"])
    write_json(
        root / "metadata" / "assumptions.json",
        json.loads(files("riskonomix").joinpath("data/assumptions.json").read_text()),
    )
    write_json(root / "metadata" / "stage_statuses.json", {})
    write_json(root / "metadata" / "diagnostics.json", {})
    p = settings.population
    provenance = {
        "package_version": version("riskonomix"),
        "application": overrides.get("application"),
        "repository": repository_provenance(),
        "python": sys.version,
        "platform": platform.platform(),
        "created_utc": datetime.now(UTC).isoformat(),
        "run_id": run_id,
        "study": settings.study_name,
        "dependencies": {
            k: version(k)
            for k in (
                "numpy",
                "polars",
                "pydantic",
                "scipy",
                "jinja2",
                "matplotlib",
                "scikit-learn",
            )
        },
        "prediction_metrics": {
            settings.model_definition(model_id).generator: metric_specification(
                settings.model_definition(model_id).generator,
                settings.prediction.cindex_score_tie_tolerance,
            )
            for model_id in settings.models
        },
        "fingerprints": {},
        "source_hashes": {
            name: code_digest(name)
            for name in (
                "clinical.py",
                "survival_model.py",
                "inputs.py",
                "treatment.py",
                "detection.py",
                "density.py",
                "config.py",
                "economics.py",
                "prediction.py",
                "concordance.py",
                "diagnostics.py",
                "hooks.py",
                "auc.py",
                "empirical.py",
                "covariates.py",
                "allocation.py",
                "allocation_diagnostics.py",
                "roc.py",
                "sensitivity.py",
                "score_scale.py",
                "randomness.py",
                "study.py",
                "persistence.py",
                "publication.py",
                "tables.py",
                "report.py",
                "result_views.py",
                "compact_report.py",
                "reanalysis.py",
                "templates/report.html.j2",
                "templates/compact.html.j2",
                "data/assumptions.json",
            )
        },
        "randomness": "PCG64 + BLAKE2b simulation-rng-v1, process/event keys",
        "calibration_women": prediction_preparation(settings).calibration_n,
        "validation_women": prediction_preparation(settings).validation_n,
        "evaluation_women": p.cohort_n * p.replications,
        "distinct_women": prediction_preparation(settings).calibration_n
        + prediction_preparation(settings).validation_n
        + p.cohort_n * p.replications,
        "evaluation_branches": p.cohort_n * p.replications * len(settings.strategies),
        "average_cohort_size": p.cohort_n,
        "scientific_validation": "not performed; selected CISNET inputs and documented Model W adaptations; software verification is separate",
    }
    write_json(root / "metadata" / "provenance.json", provenance)
    write_json(
        root / "metadata/preparation.json", prediction_preparation(settings).to_dict()
    )
    return root


@progress.activity("Load and save processed input snapshots")
def save_inputs(root: Path, settings: Settings) -> None:
    load_inputs(settings.inputs.directory)
    destination = root / "metadata" / "inputs"
    destination.mkdir(exist_ok=True)
    snapshot = input_snapshot(settings.inputs.directory)
    for name, content in progress.track(
        snapshot, "Save input snapshots", len(snapshot), "files", eta=False, log=False
    ):
        (destination / name).write_bytes(content)
    for model_id in settings.models:
        spec = settings.model_definition(model_id)
        if isinstance(spec, ScalarSpecification):
            warnings = spec.source_warnings(settings.prediction.endpoint)
            destination = root / "metadata" / "scalar" / model_id
            destination.mkdir(parents=True, exist_ok=True)
            write_json(
                destination / "metadata.json",
                {
                    "definition": spec.model_dump(mode="json"),
                    "origin": settings.models[model_id].origin,
                    "warnings": warnings,
                    "occult_score_policy": spec.occult_scores.model_dump()
                    if isinstance(spec, AUCDefinition)
                    else settings.prediction.occult_score_policy,
                },
            )
            for warning in warnings:
                progress.notice(f"{model_id}: {warning}", warning=True)
        if isinstance(spec, EmpiricalDefinition):
            destination = root / "metadata" / "empirical" / model_id
            destination.mkdir(parents=True, exist_ok=True)
            content = Path(spec.scores_path).read_bytes()
            (destination / "source.csv").write_bytes(content)
            source = load_empirical(spec, content)
            write_json(
                destination / "metadata.json", empirical_input_metadata(source, spec)
            )
        if isinstance(spec, ROCDefinition):
            destination = root / "metadata" / "roc" / model_id
            destination.mkdir(parents=True, exist_ok=True)
            content = Path(spec.curve_path).read_bytes()
            # Preserve original bytes even when coordinate validation fails.
            (destination / "source.csv").write_bytes(content)
            source = load_roc(spec, settings.prediction.endpoint, content)
            if source.transformation is not None:
                (destination / "derived.csv").write_text(curve_csv(source.curve))
            write_json(
                destination / "metadata.json",
                {
                    **input_metadata(source, spec),
                    "occult_score_policy": settings.prediction.occult_score_policy,
                },
            )
            for warning in source.warnings:
                progress.notice(f"{model_id}: {warning}", warning=True)
    provenance_path = root / "metadata" / "provenance.json"
    provenance = read_json(provenance_path)
    provenance["fingerprints"] = fingerprints(settings)
    provenance["input_hashes"] = input_hashes(settings.inputs.directory)
    write_json(provenance_path, provenance)


def stage_status(
    root: Path, stage: str, status: str, reason: str | None = None
) -> None:
    path = root / "metadata" / "stage_statuses.json"
    statuses = read_json(path)
    previous = statuses.get(stage, {})
    failures = list(previous.get("previous_failures", []))
    if previous.get("status") == "failed":
        failure = previous.get("reason")
        if failure and failure not in failures:
            failures.append(failure)
    statuses[stage] = {"status": status, "reason": reason}
    if failures:
        statuses[stage]["previous_failures"] = failures
    write_json(path, statuses)


def save_table(root: Path, name: str, table: pl.DataFrame) -> None:
    if not retains_table(root, name):
        return
    with progress.task(
        f"Write {name}.parquet · {len(table):,} rows", eta=False, log=False
    ):
        if not name.isidentifier():
            raise ValueError("Table name must be an identifier")
        path = root / "tables" / f"{name}.parquet"
        temporary = path.with_suffix(".tmp")
        table.select(sorted(table.columns)).write_parquet(
            temporary, compression="snappy"
        )
        temporary.replace(path)


@progress.activity("Update bundle schemas and artifact hashes")
def refresh_manifest(root: Path) -> None:
    schemas = {}
    for path in sorted((root / "tables").glob("*.parquet")):
        schema = pl.read_parquet_schema(path)
        schemas[path.stem] = {name: str(dtype) for name, dtype in schema.items()}
    write_json(root / "metadata" / "schemas.json", schemas)
    inventory = []
    for path in sorted(root.rglob("*")):
        if (
            not path.is_file()
            or path == root / "metadata" / "manifest.json"
            or path.name.endswith(".tmp")
        ):
            continue
        rel = path.relative_to(root).as_posix()
        inventory.append(
            {
                "path": rel,
                "sha256": file_digest(path),
                "bytes": path.stat().st_size,
                "kind": "presentation"
                if path.parent.name == "figures" or path.name == "report.html"
                else "numerical"
                if path.parent.name == "tables" and path.suffix == ".parquet"
                else "metadata",
            }
        )
    write_json(
        root / "metadata" / "manifest.json",
        {"schema_version": BUNDLE_SCHEMA_VERSION, "artifacts": inventory},
    )


@progress.activity("Verify saved artifact hashes")
def verify_bundle(root: Path) -> None:
    manifest = read_json(root / "metadata" / "manifest.json")
    if manifest["schema_version"] != BUNDLE_SCHEMA_VERSION:
        raise ValueError("Unsupported bundle schema")
    verify_artifacts(root)


def verify_artifacts(root: Path) -> None:
    """Verify opaque publication contents, without interpreting a result schema.

    A writer can safely replace/restore a previous publication even when its
    numerical schema is no longer readable. Result readers must use verify_bundle.
    """
    manifest = read_json(root / "metadata" / "manifest.json")
    for item in manifest["artifacts"]:
        path = (root / item["path"]).resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError("Invalid artifact path")
        if not path.is_file() or file_digest(path) != item["sha256"]:
            raise ValueError(f"Bundle artifact checksum mismatch: {item['path']}")


def enclosing_bundles(root: Path) -> list[Path]:
    """Find parent bundles whose inventories include this sensitivity child.

    Regenerating a child changes presentation hashes in its parent's inventory.
    Verify parents before that change; refresh them from nearest to outermost
    afterwards so the complete relocated run remains loadable.
    """
    root = root.resolve()
    parents = []
    for parent in root.parents:
        path = parent / "metadata" / "manifest.json"
        if not path.is_file():
            continue
        manifest = read_json(path)
        prefix = root.relative_to(parent).as_posix() + "/"
        if any(
            item.get("path", "").startswith(prefix)
            for item in manifest.get("artifacts", [])
        ):
            verify_bundle(parent)
            parents.append(parent)
    return parents


@progress.activity("Load and check cached records")
def cache_read(cache_root: str, stage: str, key: str, enabled: bool) -> Any | None:
    if not enabled:
        return None
    path = Path(cache_root) / stage / f"{key}.json.gz"
    if not path.exists():
        return None
    envelope = json.loads(gzip.decompress(path.read_bytes()))
    if envelope["key"] != key or digest(envelope["data"]) != envelope["sha256"]:
        raise ValueError(f"Stale or corrupted {stage} cache: {path}")
    return envelope["data"]


@progress.activity("Save cached records")
def cache_write(
    cache_root: str, stage: str, key: str, value: Any, enabled: bool
) -> None:
    if not enabled:
        return
    path = Path(cache_root) / stage / f"{key}.json.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{key}.{uuid.uuid4().hex}.tmp")
    envelope = {"key": key, "sha256": digest(value), "data": value}
    temporary.write_bytes(gzip.compress(canonical(envelope).encode(), mtime=0))
    temporary.replace(path)


@progress.activity("Check and load cached tables")
def cached_tables(
    cache_root: str, stage: str, key: str, enabled: bool
) -> dict[str, pl.DataFrame] | None:
    """Read an exact Parquet stage cache after validating every content hash."""
    if not enabled:
        return None
    root = Path(cache_root) / stage / key
    if not root.exists():
        return None
    index = read_json(root / "index.json")
    if index["key"] != key:
        raise ValueError(f"Stale {stage} table cache")
    result = {}
    for name, expected in progress.track(
        index["tables"].items(),
        "Read cached tables",
        len(index["tables"]),
        "tables",
        eta=False,
        log=False,
    ):
        if not name.isidentifier():
            raise ValueError("Invalid cached table name")
        path = root / f"{name}.parquet"
        if file_digest(path) != expected:
            raise ValueError(f"Corrupted {stage} table cache: {name}")
        with progress.task(f"Load cached {name}", eta=False, log=False):
            result[name] = pl.read_parquet(path)
    return result


@progress.activity("Save economic stage cache")
def cache_tables(
    cache_root: str,
    stage: str,
    key: str,
    tables: dict[str, pl.DataFrame],
    enabled: bool,
) -> None:
    if not enabled:
        return
    root = Path(cache_root) / stage / key
    if root.exists():
        cached_tables(cache_root, stage, key, enabled)
        return
    temporary = root.with_name(f".{key}.{uuid.uuid4().hex}.tmp")
    temporary.mkdir(parents=True)
    index: dict[str, str] = {}
    for name, table in progress.track(
        tables.items(),
        "Save cached tables",
        len(tables),
        "tables",
        eta=False,
        log=False,
    ):
        path = temporary / f"{name}.parquet"
        with progress.task(f"Cache {name} · {len(table):,} rows", eta=False, log=False):
            table.select(sorted(table.columns)).write_parquet(
                path, compression="snappy"
            )
        index[name] = file_digest(path)
    write_json(temporary / "index.json", {"key": key, "tables": index})
    # Parent writes stages serially. A concurrent run may have finished first.
    if not root.exists():
        temporary.rename(root)
