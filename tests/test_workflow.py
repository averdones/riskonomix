"""Public, persisted workflow checks using small explicitly configured cohorts."""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import subprocess
import sys
import weakref
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
import pytest
from helpers import (
    ROC,
    SANITY,
    A,
    B,
    C,
    D,
    conventional_config,
    copy_config,
    scalar_specification,
)
from polars.testing import assert_frame_equal, assert_series_equal

import riskonomix.study as orchestration
from riskonomix import PreparedStudy, StageError, Study, StudyResults
from riskonomix.cli import main
from riskonomix.inspection import inspect_bundle
from riskonomix.persistence import digest, fingerprints, read_json, refresh_manifest
from riskonomix.prediction import Endpoint

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[1]


CONFIG = SANITY


def test_occult_gaussian_noise_uses_configured_shared_draws(workflow_case, monkeypatch):
    settings = Study.from_toml(
        SANITY,
        overrides={
            "prediction.noise_mean": 3.5,
            "prediction.noise_sd": 2.7,
        },
    ).settings
    histories = workflow_case.prepared.histories[:10]
    monkeypatch.setattr(
        orchestration,
        "endpoint_for",
        lambda h, _: Endpoint(h.woman_id, "event_free", 10, 0),
    )
    controls = orchestration.noise_for(histories, settings, A)
    monkeypatch.setattr(
        orchestration, "endpoint_for", lambda h, _: Endpoint(h.woman_id, "occult", 0, 0)
    )
    np.testing.assert_array_equal(
        controls, orchestration.noise_for(histories, settings, A)
    )


def test_scalar_sources_survive_relocation_and_report_regeneration(
    workflow_case, tmp_path, monkeypatch
):
    moved = tmp_path / "relocated"
    shutil.copytree(workflow_case.results.output_dir, moved)
    record = read_json(moved / "metadata/scalar" / A / "metadata.json")
    assert record["origin"] == "illustrative"
    assert record["definition"]["source"]["reported_value"] is None
    assert record["occult_score_policy"] == "method_specific"
    protected = {
        str(p.relative_to(moved)): p.read_bytes()
        for directory in ("tables", "metadata/scalar")
        for p in (moved / directory).rglob("*")
        if p.is_file()
    }
    for name in (
        "prepare_histories",
        "generator_for",
        "noise_for",
        "simulate_branch",
        "rng_for",
    ):
        monkeypatch.setattr(orchestration, name, unexpected_scientific_work)
    saved = StudyResults.load(moved)
    saved.render_report()
    document = (moved / "report.html").read_text()
    assert "Scalar model sources and transport assumptions" in document
    assert "no external model evidence" in document
    assert inspect_bundle(moved)["checks"] == "passed"
    assert protected == {name: (moved / name).read_bytes() for name in protected}


@dataclass(frozen=True)
class WorkflowCase:
    source: Path
    overrides: dict[str, Any]
    study: Study
    prepared: PreparedStudy
    results: StudyResults


@pytest.fixture(scope="module")
def workflow_case(tmp_path_factory: pytest.TempPathFactory) -> WorkflowCase:
    root = tmp_path_factory.mktemp("workflow")
    source = copy_config(root)
    overrides: dict[str, Any] = {
        "clinical_calibration.reference_tumors": 400,
        "detection_calibration.reference_histories": 1000,
        "detection_calibration.validation_histories": 1000,
        "population.calibration_n": 300,
        "population.validation_n": 300,
        "population.cohort_n": 10,
        "population.replications": 2,
        "prediction.fit_tolerance": 0.02,
        "prediction.bootstrap_samples": 8,
        "execution.workers": 1,
        "execution.chunk_size": 100,
        "execution.cache_root": str(root / "cache"),
        "execution.output_root": str(root / "output"),
        "execution.use_cache": True,
        "execution.progress": False,
        "presentation.render": False,
    }
    study = Study.from_toml(source, overrides=overrides)
    prepared = study.prepare()
    return WorkflowCase(
        source,
        overrides,
        study,
        prepared,
        prepared.run(
            overrides={"execution.output_root": str(root / "baseline_results")}
        ),
    )


def unexpected_scientific_work(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError(
        "Scientific work unexpectedly ran while retrieving/reusing artifacts"
    )


def test_clinical_collection_releases_completed_batch_records(
    workflow_case, monkeypatch, tmp_path
):
    """Batch collection keeps the exact ledger without retaining its row objects."""
    original = orchestration._clinical_chunk
    previous: list[weakref.ReferenceType] = []
    completed = 0

    class TrackedRow(dict):
        pass

    def track_batch(args):
        nonlocal completed
        assert all(reference() is None for reference in previous)
        previous.clear()
        chunk = original(args)
        for name, rows in chunk.data.items():
            tracked = [TrackedRow(row) for row in rows]
            chunk.data[name] = tracked
            previous.extend(weakref.ref(row) for row in tracked)
        completed += 1
        return chunk

    monkeypatch.setattr(orchestration, "_clinical_chunk", track_batch)
    result = workflow_case.prepared.run(
        overrides={
            "execution.chunk_size": 3,
            "execution.use_cache": False,
            "execution.output_root": str(tmp_path / "bounded"),
        }
    )
    assert completed == 7
    assert all(reference() is None for reference in previous)
    for name in (
        "clinical_events",
        "clinical_outcomes",
        "resource_events",
        "health_intervals",
        "harms",
        "patient_outcomes",
    ):
        assert_frame_equal(
            result.table(name), workflow_case.results.table(name), check_exact=True
        )


@pytest.mark.parametrize("method", ["cindex", "auc", "roc"])
@pytest.mark.parametrize("allocation_enabled", [False, True])
def test_selected_score_scales_preserve_scientific_workflow(
    workflow_case, tmp_path, monkeypatch, method, allocation_enabled
):
    from test_score_scale import SCALES

    source = copy_config(tmp_path, ROC if method == "roc" else SANITY)
    if method == "auc":
        for key, target in ((A, 0.70), (B, 0.75)):
            card = source.parent.parent / "models" / key / "model.toml"
            card.write_text(
                card.read_text() + "\n" + scalar_specification("auc", target)
            )
        source.write_text(
            source.read_text().replace('method = "cindex"', 'method = "auc"')
        )
    overrides = {
        **workflow_case.overrides,
        "execution.output_root": str(tmp_path / "native"),
        "analyses": ["valuation_psa"],
        "psa.draws": 5,
        "presentation.figure_dpi": 40,
        "population.cohort_n": 300 if method == "cindex" and allocation_enabled else 10,
        "prediction.age_density_allocation.enabled": allocation_enabled,
        "prediction.age_density_allocation.tolerance": 0.02,
        "prediction.age_density_allocation.density_effect": {
            "A": 0,
            "B": 0.2,
            "C": 0.4,
            "D": 0.6,
        },
    }
    native = Study.from_toml(source, overrides=overrides).run()
    monkeypatch.setattr(
        orchestration.GaussianCIndexGenerator, "fit", unexpected_scientific_work
    )
    monkeypatch.setattr(
        orchestration.ROCCurveGenerator, "construct", unexpected_scientific_work
    )
    keys = [key for key in native.summary()["strategy"] if key != "conventional"]
    for scale in SCALES:
        result = Study.from_toml(
            source,
            overrides={
                **overrides,
                "execution.output_root": str(tmp_path / scale["kind"]),
                **{f"models.{key}.definition.score_scale": scale for key in keys},
            },
        ).run()
        for table in (
            "histories",
            "endpoints",
            "calibration",
            "validation",
            "clinical_events",
            "resource_events",
            "health_intervals",
            "harms",
            "patient_outcomes",
            "summary",
            "psa_draws",
            "ceac",
            "allocation_diagnostics",
            "allocation_traces",
            "allocation_subgroups",
        ):
            assert_frame_equal(
                native.table(table),
                result.table(table),
                check_exact=table not in {"summary", "patient_outcomes", "ceac"},
                rel_tol=1e-13,
                abs_tol=1e-10,
            )
        assert_frame_equal(
            native.table("clinical_outcomes").drop("score"),
            result.table("clinical_outcomes").drop("score"),
            check_exact=True,
        )
        for name in ("native_original_score", "native_score"):
            assert_series_equal(
                native.table("predictions")[name], result.table("predictions")[name]
            )
        assert not native.table("predictions")["score"].equals(
            result.table("predictions")["score"]
        )
        assert inspect_bundle(result.output_dir)["checks"] == "passed"
    prepared = Study.from_toml(source, overrides=overrides).prepare()
    with pytest.raises(ValueError, match="Stale prepared"):
        prepared.run(overrides={f"models.{keys[0]}.definition.score_scale": SCALES[1]})
    if method == "roc" and allocation_enabled:
        parallel = Study.from_toml(
            source,
            overrides={
                **overrides,
                "execution.workers": 2,
                "execution.chunk_size": 5,
                "execution.output_root": str(tmp_path / "parallel"),
                **{f"models.{key}.definition.score_scale": SCALES[-1] for key in keys},
            },
        ).run()
        assert_frame_equal(
            parallel.table("predictions"), result.table("predictions"), check_exact=True
        )
        assert_frame_equal(
            parallel.table("clinical_events"),
            result.table("clinical_events"),
            check_exact=True,
        )
    moved = tmp_path / "relocated"
    shutil.copytree(result.output_dir, moved)
    protected = {
        str(p.relative_to(moved)): p.read_bytes()
        for p in moved.rglob("*")
        if p.is_file() and p.name not in {"manifest.json", "stage_statuses.json"}
    }
    for name in (
        "prepare_histories",
        "generator_for",
        "noise_for",
        "simulate_branch",
        "rng_for",
    ):
        monkeypatch.setattr(orchestration, name, unexpected_scientific_work)
    StudyResults.load(moved).render_report()
    assert inspect_bundle(moved)["checks"] == "passed"
    assert "score distributions" in (moved / "report.html").read_text()
    assert protected == {name: (moved / name).read_bytes() for name in protected}


@pytest.mark.parametrize(
    "scale",
    [
        {"kind": "normal", "mean": 1e300, "sd": 1},
        {
            "kind": "logitnormal_mixture",
            "components": [
                {"weight": 0.4, "logit_mean": 1000, "logit_sd": 1},
                {"weight": 0.6, "logit_mean": 1100, "logit_sd": 2},
            ],
        },
    ],
)
def test_unrepresentable_scale_preserves_fit_and_previous_publication(
    workflow_case, scale
):
    previous = (
        workflow_case.results.output_dir / "metadata/manifest.json"
    ).read_bytes()
    with pytest.raises(StageError, match="collapsed scores") as caught:
        Study.from_toml(
            workflow_case.source,
            overrides={
                **workflow_case.overrides,
                "execution.output_root": str(workflow_case.results.output_dir.parent),
                f"models.{A}.definition.score_scale": scale,
            },
        ).run()
    assert (
        previous
        == (workflow_case.results.output_dir / "metadata/manifest.json").read_bytes()
    )
    partial = StudyResults.load(caught.value.output_dir)
    assert partial.table("calibration")["success"].all()
    assert partial.table("validation").height == 2
    assert (
        read_json(partial.output_dir / "metadata/stage_statuses.json")["models"][
            "status"
        ]
        == "failed"
    )


@pytest.fixture(scope="module")
def roc_case(workflow_case: WorkflowCase, tmp_path_factory) -> WorkflowCase:
    root = tmp_path_factory.mktemp("roc-workflow")
    source = copy_config(root, ROC)
    overrides = {
        **workflow_case.overrides,
        "analyses": [
            "valuation_psa"
        ],  # Core ROC fixture; scenarios have separate small tests.
        "execution.output_root": str(root / "output"),
    }
    study = Study.from_toml(source, overrides=overrides)
    prepared = study.prepare()
    return WorkflowCase(
        source,
        overrides,
        study,
        prepared,
        prepared.run(
            overrides={"execution.output_root": str(root / "baseline_results")}
        ),
    )


def test_roc_workflow_preserves_histories_and_frozen_calibration(
    roc_case, workflow_case
):
    for name in ("histories", "endpoints"):
        assert_frame_equal(
            roc_case.results.table(name),
            workflow_case.results.table(name).filter(pl.col("role") != "validation"),
        )
    assert roc_case.results.table("validation").is_empty()
    calibration = roc_case.results.table("calibration")
    assert calibration["success"].all()
    assert calibration["preparation_kind"].to_list() == ["construction", "construction"]
    assert calibration["coefficient"].null_count() == 2
    assert calibration["target"].null_count() == 2
    assert calibration["theoretical_auc"].to_list() == pytest.approx([0.7, 0.7])
    assert roc_case.results.table("traces").is_empty()
    predictions = roc_case.results.table("predictions")
    for model_id in (C, D):
        rows = predictions.filter(pl.col("model_id") == model_id)
        scores = rows.filter(pl.col("role") == "calibration")["score"].to_numpy()
        expected = np.quantile(scores, roc_case.study.settings.screening.percentiles)
        assert rows["thresholds"].list.len().unique().to_list() == [2]
        for value in rows["thresholds"].unique().to_list():
            assert value == pytest.approx(list(expected))
    assert len(roc_case.results.table("roc_operating_points")) == 10
    assert inspect_bundle(roc_case.results.output_dir)["checks"] == "passed"
    assert set(roc_case.results.summary()["strategy"]) == {C, D}


def test_roc_reuses_construction_and_refreshes_only_policy_percentiles(
    roc_case, monkeypatch
):
    monkeypatch.setattr(
        orchestration.ROCCurveGenerator, "construct", unexpected_scientific_work
    )
    repeated = roc_case.study.run()
    assert_frame_equal(
        roc_case.results.table("predictions"), repeated.table("predictions")
    )
    refreshed = roc_case.prepared.run(overrides={"screening.percentiles": [0.70, 0.90]})
    assert_series_equal(
        roc_case.results.table("predictions")["score"],
        refreshed.table("predictions")["score"],
    )
    assert not roc_case.results.table("predictions")["thresholds"].equals(
        refreshed.table("predictions")["thresholds"]
    )
    for name in (
        "roc_vertices",
        "roc_intervals",
        "roc_operating_points",
        "roc_empirical",
        "roc_summary",
    ):
        assert_frame_equal(roc_case.results.table(name), refreshed.table(name))
    assert inspect_bundle(refreshed.output_dir)["checks"] == "passed"


def test_roc_worker_chunk_invariance(roc_case):
    alternate = Study.from_toml(
        roc_case.source,
        overrides={
            **roc_case.overrides,
            "execution.workers": 2,
            "execution.chunk_size": 7,
            "execution.use_cache": False,
        },
    ).run()
    for name in (
        "histories",
        "endpoints",
        "calibration",
        "validation",
        "predictions",
        "roc_vertices",
        "roc_operating_points",
        "roc_empirical",
        "clinical_outcomes",
        "summary",
    ):
        assert_frame_equal(roc_case.results.table(name), alternate.table(name))


def test_roc_reports_and_inspection_use_only_relocated_saved_artifacts(
    roc_case, tmp_path, monkeypatch
):
    isolated = tmp_path / "source"
    isolated.mkdir()
    source = copy_config(isolated, ROC)
    results = Study.from_toml(
        source,
        overrides=roc_case.overrides,
    ).run()
    moved = tmp_path / "relocated"
    shutil.copytree(results.output_dir, moved)
    shutil.rmtree(isolated)
    numerical = {
        str(p.relative_to(moved)): p.read_bytes()
        for dirname in ("tables", "metadata/roc")
        for p in (moved / dirname).rglob("*")
        if p.is_file()
    }
    for name in (
        "prepare_histories",
        "generator_for",
        "noise_for",
        "simulate_branch",
        "rng_for",
    ):
        monkeypatch.setattr(orchestration, name, unexpected_scientific_work)
    saved = StudyResults.load(moved)
    assert saved.render_report() == moved / "report.html"
    document = (moved / "report.html").read_text()
    assert "Theoretical AUC" in document
    assert "Evaluation C-index (not targeted)" in document
    assert "Published C-index (comparison only)" in document
    assert "Gaussian scores" not in document
    assert "Fitting target reached?" not in document
    assert "score &gt; the same native threshold" in document
    assert "Selected-scale population rates" in document
    assert (moved / "figures/roc_comparison.png").is_file()
    assert (moved / "figures/roc_score_distributions.png").is_file()
    assert inspect_bundle(moved)["checks"] == "passed"
    assert numerical == {name: (moved / name).read_bytes() for name in numerical}


def test_roc_modified_source_rejects_stale_preparation_and_reuses_histories(
    roc_case, tmp_path, monkeypatch
):
    source = copy_config(tmp_path, ROC)
    study = Study.from_toml(source, overrides=roc_case.overrides)
    prepared = study.prepare()
    curve = tmp_path / "config/models/model_c_roc_low_fpr/roc.csv"
    curve.write_text(curve.read_text().replace("0.2,0.6", "0.2,0.5"))
    with pytest.raises(ValueError, match="Stale prepared"):
        prepared.run()
    for name in ("prepare_candidate", "fit_cures", "fit_detection"):
        monkeypatch.setattr(orchestration, name, unexpected_scientific_work)
    constructed = []
    construct = orchestration.ROCCurveGenerator.construct

    def track_construct(self, source):
        constructed.append(self.model_id)
        return construct(self, source)

    monkeypatch.setattr(orchestration.ROCCurveGenerator, "construct", track_construct)
    changed = study.run()
    assert constructed == [C]
    assert_frame_equal(changed.histories(), roc_case.results.histories())
    assert not changed.table("predictions")["score"].equals(
        roc_case.results.table("predictions")["score"]
    )
    assert changed.table("roc_summary").filter(pl.col("model_id") == C)[
        "theoretical_auc"
    ].item() == pytest.approx(0.65)


def test_roc_undefined_small_sample_still_runs_and_renders(roc_case):
    results = Study.from_toml(
        roc_case.source,
        overrides={
            **roc_case.overrides,
            "population.calibration_n": 1,
            "population.validation_n": 1,
            "population.cohort_n": 2,
        },
    ).run()
    assert results.table("calibration")["success"].all()
    assert results.table("validation").is_empty()
    assert results.histories().filter(pl.col("role") == "validation").is_empty()
    assert results.table("roc_empirical").is_empty()
    assert results.render_report() is not None
    assert inspect_bundle(results.output_dir)["checks"] == "passed"


def test_roc_bad_input_preserves_source_and_failure_bundle(roc_case, tmp_path):
    bad = tmp_path / "partial.csv"
    bad.write_text("fpr,tpr\n0,0\n0.2,0.6\n")
    study = Study.from_toml(
        roc_case.source,
        overrides={
            **roc_case.overrides,
            f"models.{C}.definition.curve_path": str(bad),
        },
    )
    with pytest.raises(StageError, match="inputs failed") as failure:
        study.run()
    bundle = failure.value.output_dir
    assert (bundle / f"metadata/roc/{C}/source.csv").read_bytes() == bad.read_bytes()
    assert (
        read_json(bundle / "metadata/stage_statuses.json")["inputs"]["status"]
        == "failed"
    )
    StudyResults.load(bundle)


def test_roc_inspection_detects_operating_point_corruption(roc_case, tmp_path):
    bundle = tmp_path / "corrupt"
    shutil.copytree(roc_case.results.output_dir, bundle)
    path = bundle / "tables/roc_operating_points.parquet"
    frame = pl.read_parquet(path)
    frame[0, "target_fpr"] = 0.9
    frame.write_parquet(path)
    refresh_manifest(bundle)
    with pytest.raises(ValueError, match="ROC operating-point"):
        inspect_bundle(bundle)


@pytest.mark.parametrize("conventional", [False, True])
def test_progress_matches_work_and_preserves_numerical_artifacts(
    workflow_case, monkeypatch, capsys, conventional
):
    from riskonomix import _progress as progress
    from riskonomix.report import TABLE_NAMES

    strategies = [A, B] + (["conventional"] if conventional else [])
    overrides = {
        "strategies": strategies,
        "execution.use_cache": False,
        "execution.chunk_size": 7,  # Cross a replication boundary; final batch is partial.
        "analyses": ["valuation_psa"],
        "psa.draws": 7,
        "presentation.render": True,
        "presentation.figure_dpi": 30,
    }
    silent = workflow_case.prepared.run(
        overrides={
            **overrides,
            "execution.output_root": str(workflow_case.source.parent / "silent"),
        }
    )
    tasks = []
    enter = progress.Task.__enter__

    def observe(self):
        tasks.append(self)
        return enter(self)

    monkeypatch.setattr(progress.Task, "__enter__", observe)
    capsys.readouterr()
    visible = workflow_case.prepared.run(
        overrides={**overrides, "execution.progress": True}
    )
    captured = capsys.readouterr()
    assert numerical_hashes(silent.output_dir) == numerical_hashes(visible.output_dir)
    assert captured.out == ""
    log = captured.err
    for name in ("replication 1/2 complete", "replication 2/2 complete"):
        assert log.count(name) == 1
    assert "20 women" in log and f"{len(strategies)} strategies" in log
    assert "evaluation" not in log and "Clinical pairs" not in log
    order = [
        "Run screening experiment",
        "Assemble and save clinical records",
        "Calculate costs and health outcomes",
        "Aggregate economic results",
        "Run optional analyses",
        "Create report",
        "Finalize saved artifacts",
    ]
    assert [log.index(label) for label in order] == sorted(
        log.index(label) for label in order
    )
    expected = {
        "Run screening experiment": (20, "women"),
        "Price resource events": (len(visible.table("resource_events")), "events"),
        "Value alive intervals": (len(visible.table("health_intervals")), "intervals"),
        "Valuation PSA": (7, "price draws"),
        "Generate figures": (4, "figures"),
        "Assemble clinical tables": (5, "tables"),
        "Save clinical tables": (5, "tables"),
        "Save economic tables": (9, "tables"),
        "Load report tables": (
            sum(
                (visible.output_dir / "tables" / f"{name}.parquet").exists()
                for name in TABLE_NAMES
            ),
            "tables",
        ),
    }
    for label, (count, unit) in expected.items():
        matches = [task for task in tasks if task.label == label]
        assert len(matches) == 1, label
        assert matches[0].completed == matches[0].total == count, label
        assert matches[0].unit == unit
    assert any(
        task.label.startswith("Hash ")
        and task.completed == task.total
        and task.completed > 0
        for task in tasks
    )
    assert progress.current() is None
    StudyResults.load(visible.output_dir)
    monkeypatch.setattr(orchestration, "prepare_histories", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "_clinical_chunk", unexpected_scientific_work)
    assert main(["report", str(visible.output_dir)]) == 0
    report_output = capsys.readouterr()
    assert "Create report" in report_output.err
    assert "Load report tables" in report_output.err
    assert "Run screening experiment" not in report_output.err
    assert "report.html" in report_output.out
    assert numerical_hashes(silent.output_dir) == numerical_hashes(visible.output_dir)


@pytest.mark.parametrize("enabled", [False, True])
def test_cli_final_results_follow_bookkeeping_and_use_separate_streams(
    workflow_case, capsys, monkeypatch, enabled
):
    from riskonomix import _progress as progress
    from riskonomix.persistence import verify_bundle

    original = progress.results_table

    def final_table(summary, config, elapsed, root, failed):
        assert progress.current() is None
        verify_bundle(root)
        original(summary, config, elapsed, root, failed)

    monkeypatch.setattr(progress, "results_table", final_table)
    overrides = {**workflow_case.overrides, "execution.progress": enabled}
    arguments = [
        "run",
        "--config",
        str(workflow_case.source),
    ]
    for name, value in overrides.items():
        arguments.extend(["--set", f"{name}={json.dumps(value)}"])
    capsys.readouterr()
    assert main(arguments) == 0
    captured = capsys.readouterr()
    assert "Run complete" in captured.out
    assert "Discounted lifetime means per woman" in captured.out
    assert "Model A" in captured.out and "QALYs" in captured.out
    assert "Saved bundle:" in captured.out
    assert "Report:" not in captured.out
    assert ("Riskonomix · sanity_check" in captured.err) == enabled
    assert ("Reused cached" in captured.err) == enabled
    assert ("Finalize bundle schemas and hashes" in captured.err) == enabled
    assert "Run complete" not in captured.err


def test_nested_sensitivity_progress_has_one_session_and_parent_context(
    workflow_case, capsys
):
    capsys.readouterr()
    result = workflow_case.prepared.run(
        overrides={
            "analyses": ["sensitivity"],
            "sensitivity.areas": ["accuracy"],
            "sensitivity.targets": [0.70, 0.75],
            "execution.progress": True,
        }
    )
    log = capsys.readouterr().err
    assert log.count("Riskonomix ·") == 1
    assert "1 unique child runs" in log and "parent baseline reused" in log
    assert log.count("Done: Run screening experiment") == 1
    assert log.count("Done: Sensitivity analysis") == 1
    assert (result.table("sensitivity")["status"] == "complete").all()


def numerical_hashes(root: Path) -> dict[str, str]:
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted((root / "tables").glob("*.parquet"))
    }


def test_public_preparation_execution_and_result_access_are_separate(
    workflow_case: WorkflowCase, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = workflow_case
    assert case.prepared.output_dir != case.results.output_dir
    assert not (case.prepared.output_dir / "tables" / "summary.parquet").exists()
    monkeypatch.setattr(orchestration, "prepare_histories", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "_clinical_chunk", unexpected_scientific_work)
    loaded = StudyResults.load(case.results.output_dir)
    assert len(loaded.histories()) == 620
    summary = loaded.summary()
    assert set(summary["strategy"]) == {A, B}
    assert (summary["average_cohort_size"] == 10).all()
    assert (summary["computational_sample_size"] == 20).all()
    assert len(loaded.table("patient_outcomes")) == 40
    inventory = loaded.artifact_inventory()
    assert "tables/summary.parquet" in inventory["path"].to_list()
    assert "metadata/config.json" in inventory["path"].to_list()
    assert (loaded.output_dir / "metadata/manifest.json").is_file()
    assert not list(loaded.output_dir.glob("*.json"))
    assert not list(loaded.output_dir.glob("*.toml"))
    with pytest.raises(KeyError, match="unavailable"):
        loaded.table("ceac")
    with pytest.raises(ValueError, match="identifier"):
        loaded.table("../config")
    statuses = read_json(loaded.output_dir / "metadata" / "stage_statuses.json")
    assert statuses["valuation"]["status"] == "complete"
    assert statuses["valuation_psa"]["status"] == "not_requested"
    assert (
        "no parameter-uncertainty analysis ran" in statuses["valuation_psa"]["reason"]
    )
    provenance = read_json(loaded.output_dir / "metadata" / "provenance.json")
    assert provenance["distinct_women"] == 620
    assert provenance["evaluation_branches"] == 40
    assert len(loaded.clinical_calibration()) == 200
    assert statuses["clinical_calibration"]["status"] == "complete"
    assert (
        read_json(loaded.output_dir / "metadata/clinical_calibration.json")[
            "retained_study_women"
        ]
        == 0
    )


def test_repeated_execution_reuses_compatible_cached_histories_models_and_branches(
    workflow_case: WorkflowCase, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = workflow_case
    monkeypatch.setattr(orchestration, "prepare_candidate", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "simulate_branch", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "fit_cures", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "_prediction_rows", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "value_ledgers", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "analyze_outcomes", unexpected_scientific_work)
    monkeypatch.setattr(
        orchestration.GaussianCIndexGenerator, "fit", unexpected_scientific_work
    )
    reused = case.study.run()
    assert reused.output_dir != case.results.output_dir
    for name in (
        "histories",
        "calibration",
        "clinical_calibration",
        "validation",
        "predictions",
        "patient_outcomes",
        "summary",
    ):
        assert_frame_equal(
            case.results.table(name), reused.table(name), check_exact=True
        )


def test_worker_and_chunk_configuration_does_not_change_numerical_results(
    workflow_case: WorkflowCase,
) -> None:
    case = workflow_case
    changed = Study.from_toml(
        case.source,
        overrides={
            **case.overrides,
            "execution.workers": 2,
            "execution.chunk_size": 73,
        },
    )
    assert fingerprints(changed.settings) == fingerprints(case.study.settings)
    results = changed.run()
    for name in (
        "histories",
        "endpoints",
        "calibration",
        "validation",
        "predictions",
        "resource_events",
        "health_intervals",
        "harms",
        "patient_outcomes",
        "replication_outcomes",
        "summary",
    ):
        assert_frame_equal(
            case.results.table(name), results.table(name), check_exact=True
        )


def test_valuation_override_reuses_clinical_paths_and_changes_only_pricing(
    workflow_case: WorkflowCase, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = workflow_case
    monkeypatch.setattr(orchestration, "simulate_branch", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "fit_cures", unexpected_scientific_work)
    original_price = case.study.settings.economics.prediction_cost
    results = case.prepared.run(
        overrides={"economics.prediction_cost": original_price + 25}
    )
    for name in (
        "histories",
        "calibration",
        "resource_events",
        "health_intervals",
        "harms",
    ):
        assert_frame_equal(
            case.results.table(name), results.table(name), check_exact=True
        )
    old, new = case.results.table("patient_outcomes"), results.table("patient_outcomes")
    np.testing.assert_allclose(new["cost"] - old["cost"], 25)
    np.testing.assert_allclose(new["cost_undiscounted"] - old["cost_undiscounted"], 25)
    assert_series_equal(new["qaly"], old["qaly"], check_exact=True)
    original_incremental = case.results.table("incremental_outcomes")[
        "incremental_cost"
    ]
    np.testing.assert_allclose(
        results.table("incremental_outcomes")["incremental_cost"],
        original_incremental,
        atol=1e-10,
    )


def test_four_risk_bands_assign_intervals_and_audit_every_band(
    workflow_case: WorkflowCase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        orchestration.GaussianCIndexGenerator, "fit", unexpected_scientific_work
    )
    intervals = [3.0, 2.0, 1.5, 1.0]
    results = workflow_case.prepared.run(
        overrides={
            "screening.percentiles": [0.30, 0.60, 0.90],
            "screening.intervals_years": intervals,
        }
    )
    assert inspect_bundle(results.output_dir)["checks"] == "passed"
    bands = results.table("risk_bands")
    for _, group in bands.group_by("strategy", "role"):
        assert group["band"].to_list() == [1, 2, 3, 4]
        assert group["interval_years"].to_list() == intervals
        assert group["fraction"].sum() == pytest.approx(1)
        assert group["lower"][0] is None and group["upper"][-1] is None
        assert group["upper"][:-1].to_list() == group["lower"][1:].to_list()
    assert set(results.table("cutoff_audit")["cutoff_index"]) == {1, 2, 3}
    outcomes = results.table("clinical_outcomes")
    for row in results.table("strategy_cutoffs").to_dicts():
        if row["thresholds"] is None:
            continue
        assert len(row["thresholds"]) == 3
        arm = outcomes.filter(pl.col("strategy") == row["strategy"])
        assert len(arm)
        assert arm["interval_years"].to_list() == [
            intervals[sum(score >= c for c in row["thresholds"])]
            for score in arm["score"]
        ]


def test_policy_percentile_override_recomputes_thresholds_without_refitting(
    workflow_case: WorkflowCase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        orchestration.GaussianCIndexGenerator, "fit", unexpected_scientific_work
    )
    results = workflow_case.prepared.run(
        overrides={"screening.percentiles": [0.50, 0.90]}
    )
    original = workflow_case.results.table("predictions")
    updated = results.table("predictions")
    assert_series_equal(original["score"], updated["score"], check_exact=True)
    for (model_id,), group in updated.group_by("model_id"):
        scores = group.filter(pl.col("role") == "calibration")["score"]
        lower, upper = np.quantile(scores, [0.50, 0.90])
        saved = np.vstack(group["thresholds"].to_list())
        np.testing.assert_allclose(saved[:, 0], lower)
        np.testing.assert_allclose(saved[:, 1], upper)
        assert not np.isclose(
            lower,
            original.filter(pl.col("model_id") == model_id)[0, "thresholds"][0],
        )
    assert_frame_equal(
        workflow_case.results.table("calibration"),
        results.table("calibration"),
        check_exact=True,
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"disease.growth_mean_per_month": 0.13},
        {f"models.{B}.definition.target": 0.80},
        {"execution.seed": 42},
        {"population.cohort_n": 11},
        {"treatment.chemotherapy_effect": 0.68},
        {"clinical_calibration.reference_tumors": 401},
    ],
)
def test_stale_prepared_histories_or_models_are_rejected(
    workflow_case: WorkflowCase, overrides: dict[str, Any]
) -> None:
    with pytest.raises(ValueError, match="Stale prepared inputs"):
        workflow_case.prepared.run(overrides=overrides)


def test_corrupted_cache_checksum_is_rejected_and_failure_is_saved(
    workflow_case: WorkflowCase,
    tmp_path: Path,
) -> None:
    case = workflow_case
    cache = tmp_path / "cache"
    shutil.copytree(case.study.settings.execution.cache_root, cache)
    # Other tests populate the same cache with different cohort/chunk settings.
    # Corrupt the exact first calibration chunk this study will request.
    key = digest(
        [
            fingerprints(case.study.settings)["histories"],
            "calibration",
            0,
            0,
            min(
                case.study.settings.execution.chunk_size,
                case.study.settings.population.calibration_n,
            ),
        ]
    )
    path = cache / "history_chunks" / f"{key}.json.gz"
    envelope = json.loads(gzip.decompress(path.read_bytes()))
    envelope["sha256"] = "incorrect checksum"
    path.write_bytes(gzip.compress(json.dumps(envelope).encode()))
    study = Study.from_toml(
        case.source,
        overrides={
            **case.overrides,
            "execution.cache_root": str(cache),
            "execution.output_root": str(tmp_path / "output"),
        },
    )
    with pytest.raises(StageError, match="corrupted.*cache") as captured:
        study.prepare()
    root = captured.value.output_dir
    assert (
        read_json(root / "metadata" / "stage_statuses.json")["histories"]["status"]
        == "failed"
    )
    StudyResults.load(root)


@pytest.mark.parametrize(
    "stage,table", [("predictions", "predictions"), ("valuation", "summary")]
)
def test_corrupted_table_cache_is_rejected_and_prior_stages_are_preserved(
    workflow_case: WorkflowCase,
    tmp_path: Path,
    stage: str,
    table: str,
) -> None:
    case = workflow_case
    cache = tmp_path / "cache"
    shutil.copytree(case.study.settings.execution.cache_root, cache)
    key = "scores" if stage == "predictions" else stage
    path = cache / stage / fingerprints(case.study.settings)[key] / f"{table}.parquet"
    path.write_bytes(path.read_bytes() + b"unexpected suffix")
    with pytest.raises(StageError, match=f"Corrupted {stage} table cache") as captured:
        case.prepared.run(
            overrides={
                "execution.cache_root": str(cache),
                "execution.output_root": str(tmp_path / "output"),
            }
        )
    results = StudyResults.load(captured.value.output_dir)
    assert len(results.histories()) == 620
    statuses = read_json(results.output_dir / "metadata" / "stage_statuses.json")
    assert statuses["models"]["status"] == "complete"
    assert statuses[stage]["status"] == "failed"
    if stage == "valuation":
        assert statuses["clinical"]["status"] == "complete"
        assert not results.table("health_intervals").is_empty()


def test_unattainable_fit_saves_history_trace_and_failure_reason(
    workflow_case: WorkflowCase,
    tmp_path: Path,
) -> None:
    case = workflow_case
    study = Study.from_toml(
        case.source,
        overrides={
            **case.overrides,
            "prediction.coefficient_upper": 0.000001,
            "prediction.fit_tolerance": 0.000001,
            "execution.output_root": str(tmp_path / "output"),
        },
    )
    with pytest.raises(StageError, match="models failed") as captured:
        study.prepare()
    results = StudyResults.load(captured.value.output_dir)
    assert len(results.histories()) == 620
    assert not results.table("calibration")["success"].any()
    assert results.table("calibration")["reason"].is_not_null().all()
    assert len(results.table("traces")) >= 4
    statuses = read_json(results.output_dir / "metadata" / "stage_statuses.json")
    assert statuses["histories"]["status"] == "complete"
    assert statuses["models"]["status"] == "failed"
    with pytest.raises(KeyError):
        results.summary()


def test_optional_psa_failure_preserves_core_numerical_results(
    workflow_case: WorkflowCase,
    monkeypatch: pytest.MonkeyPatch,
    capsys,
) -> None:
    def fail_psa(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("injected PSA failure")

    monkeypatch.setattr(orchestration, "run_valuation_psa", fail_psa)
    results = workflow_case.prepared.run(
        overrides={"analyses": ["valuation_psa"], "execution.progress": True}
    )
    assert "Core numerical results remain saved" in capsys.readouterr().err
    assert_frame_equal(
        results.summary(), workflow_case.results.summary(), check_exact=True
    )
    statuses = read_json(results.output_dir / "metadata" / "stage_statuses.json")
    assert statuses["valuation"]["status"] == "complete"
    assert statuses["valuation_psa"] == {
        "status": "failed",
        "reason": "injected PSA failure",
    }
    StudyResults.load(results.output_dir)


def test_public_valuation_psa_reuses_paths_and_saves_all_selected_strategies(
    workflow_case: WorkflowCase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(orchestration, "simulate_branch", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "fit_cures", unexpected_scientific_work)
    results = workflow_case.prepared.run(
        overrides={"analyses": ["valuation_psa"], "psa.draws": 7}
    )
    assert_frame_equal(
        results.summary(), workflow_case.results.summary(), check_exact=True
    )
    assert len(results.table("psa_draws")) == 7
    assert len(results.table("psa_strategy_outcomes")) == 14
    ceac = results.table("ceac")
    assert set(ceac["strategy"]) == {A, B}
    np.testing.assert_allclose(
        ceac.group_by("wtp").agg(pl.col("probability_best").sum())["probability_best"],
        1,
    )
    assert results.table("psa_summary")["prediction_price_cancels"].all()
    assert (
        read_json(results.output_dir / "metadata" / "stage_statuses.json")[
            "valuation_psa"
        ]["status"]
        == "complete"
    )
    StudyResults.load(results.output_dir)


def test_sensitivity_keeps_prepared_women_and_saves_child_bundles(
    workflow_case: WorkflowCase,
    tmp_path: Path,
) -> None:
    results = workflow_case.prepared.run(
        overrides={
            "analyses": ["sensitivity"],
            "sensitivity.areas": ["accuracy"],
            "sensitivity.targets": [0.70, 0.75],
        }
    )
    sensitivity = results.table("sensitivity")
    assert set(sensitivity["target"]) == {0.70, 0.75}
    assert (sensitivity["status"] == "complete").all()
    from riskonomix.publication import experiment_lock

    child = StudyResults.load(results.output_dir / sensitivity["bundle"][0])
    before = artifact_hashes(results.output_dir)
    with experiment_lock(workflow_case.study.settings):
        with pytest.raises(ValueError, match="active writer"):
            child.render_report()
    assert artifact_hashes(results.output_dir) == before
    moved = tmp_path / "relocated sensitivity"
    shutil.move(str(results.output_dir), moved)
    results = StudyResults.load(moved)
    parent_numerical = numerical_hashes(moved)
    for relative in sensitivity["bundle"].unique():
        child = StudyResults.load(results.output_dir / relative)
        assert (child.output_dir / "metadata/manifest.json").is_file()
        assert_frame_equal(
            child.histories(), workflow_case.results.histories(), check_exact=True
        )
        assert len(child.table("patient_outcomes")) == 40
        numerical = numerical_hashes(child.output_dir)
        assert child.render_report() is not None
        assert numerical_hashes(child.output_dir) == numerical
        StudyResults.load(child.output_dir)
        StudyResults.load(moved)
    assert results.render_report() is not None
    assert numerical_hashes(moved) == parent_numerical
    StudyResults.load(moved)
    inventory = results.artifact_inventory()
    for relative in sensitivity["bundle"].unique():
        prefix = "" if relative == "." else relative + "/"
        assert (
            inventory.filter(pl.col("path") == f"{prefix}tables/summary.parquet")[
                0, "kind"
            ]
            == "numerical"
        )
        assert (
            inventory.filter(pl.col("path") == f"{prefix}report.html")[0, "kind"]
            == "presentation"
        )
    assert_frame_equal(
        results.summary(), workflow_case.results.summary(), check_exact=True
    )


def test_presentation_failure_preserves_completed_results(
    workflow_case: WorkflowCase,
    monkeypatch: pytest.MonkeyPatch,
    capsys,
) -> None:
    import riskonomix.report

    def fail_report(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("injected rendering failure")

    monkeypatch.setattr(riskonomix.report, "render_report", fail_report)
    results = workflow_case.prepared.run(
        overrides={"presentation.render": True, "execution.progress": True}
    )
    assert "Numerical results remain saved" in capsys.readouterr().err
    assert_frame_equal(
        results.summary(), workflow_case.results.summary(), check_exact=True
    )
    statuses = read_json(results.output_dir / "metadata" / "stage_statuses.json")
    assert statuses["valuation"]["status"] == "complete"
    assert statuses["presentation"] == {
        "status": "failed",
        "reason": "injected rendering failure",
    }
    StudyResults.load(results.output_dir)


def test_moved_bundle_regenerates_without_original_source_cache_or_scientific_work(
    workflow_case: WorkflowCase,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = workflow_case
    original = tmp_path / "original"
    original.mkdir()
    source = copy_config(original)
    cache = original / "cache"
    shutil.copytree(case.study.settings.execution.cache_root, cache)
    from riskonomix.inputs import data_directory

    shutil.copytree(data_directory("processed"), original / "input_tables")
    study = Study.from_toml(
        source,
        overrides={
            **case.overrides,
            "execution.cache_root": str(cache),
            "execution.output_root": str(original / "output"),
            "inputs.directory": str(original / "input_tables"),
        },
    )
    results = study.run()
    numerical = numerical_hashes(results.output_dir)
    moved = tmp_path / "relocated-bundle"
    shutil.move(str(results.output_dir), moved)
    shutil.rmtree(original)
    monkeypatch.setattr(orchestration, "prepare_histories", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "_clinical_chunk", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "rng_for", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "cache_read", unexpected_scientific_work)
    monkeypatch.chdir(tmp_path)
    loaded = StudyResults.load(moved)
    report = loaded.render_report()
    assert report is not None and report.is_file()
    assert {path.name for path in moved.iterdir() if path.is_file()} == {"report.html"}
    assert "CEAC" in report.read_text()
    assert numerical_hashes(moved) == numerical
    assert_frame_equal(loaded.summary(), case.results.summary(), check_exact=True)
    StudyResults.load(moved)
    assert inspect_bundle(moved)["checks"] == "passed"


def test_bundle_hash_tampering_is_rejected(
    workflow_case: WorkflowCase, tmp_path: Path
) -> None:
    moved = tmp_path / "tampered"
    shutil.copytree(workflow_case.results.output_dir, moved)
    target = moved / "tables" / "summary.parquet"
    target.write_bytes(target.read_bytes() + b"unexpected suffix")
    with pytest.raises(ValueError, match="checksum mismatch"):
        StudyResults.load(moved)


@pytest.mark.parametrize("mechanism", ["cisnet_2018_digital", "registry_2013_film"])
def test_conventional_only_no_onset_or_attendance_handles_empty_resource_ledgers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    mechanism,
) -> None:
    original = orchestration.prepare_candidate
    monkeypatch.setattr(
        orchestration,
        "prepare_candidate",
        lambda *args: replace(original(*args), episodes=()),
    )
    study = Study.from_toml(
        conventional_config(tmp_path),
        overrides={
            "population.calibration_n": 1,
            "population.validation_n": 1,
            "population.cohort_n": 2,
            "population.replications": 2,
            "clinical_calibration.reference_tumors": 400,
            "detection_calibration.reference_histories": 1000,
            "detection_calibration.validation_histories": 1000,
            "detection.attendance": 0.0,
            "detection.mechanism": mechanism,
            **(
                {
                    "density.mechanism": "none",
                    "detection_calibration.screening_start_age": 25.0,
                    "detection_calibration.screening_stop_age": 84.0,
                }
                if mechanism == "registry_2013_film"
                else {}
            ),
            "execution.workers": 1,
            "execution.progress": True,
            "execution.use_cache": False,
            "execution.output_root": str(tmp_path / "output"),
            "presentation.render": False,
        },
    )
    results = study.run()
    assert "Done: Price resource events · 0 events" in capsys.readouterr().err
    assert results.table("resource_events").is_empty()
    assert results.table("valued_events").is_empty()
    assert results.table("harms").is_empty()
    patients = results.table("patient_outcomes")
    assert len(patients) == 4
    assert (patients["cost"] == 0).all()
    assert (patients["cost_undiscounted"] == 0).all()
    assert (patients["life_years"] > 0).all()
    assert (patients["qaly"] > 0).all()
    assert results.table("calibration").is_empty()
    assert results.table("validation").is_empty()
    StudyResults.load(results.output_dir)
    assert inspect_bundle(results.output_dir)["checks"] == "passed"
    results.render_report()
    assert (results.output_dir / "report.html").is_file()
    if mechanism == "registry_2013_film":
        for name in (
            "detection_calibration",
            "detection_validation",
            "detection_curves",
        ):
            table = results.table(name)
            assert table.is_empty() and table.width > 0


def test_installed_wheel_operates_outside_checkout(tmp_path: Path) -> None:
    """Install the wheel with already synced dependencies and no network."""
    uv = shutil.which("uv")
    assert uv is not None, "The supported verification environment requires uv"
    dist = tmp_path / "dist"
    built = subprocess.run(
        [uv, "build", "--offline", "--out-dir", str(dist)],
        cwd=REPO,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stdout + built.stderr
    wheel = next(dist.glob("riskonomix-*.whl"))
    environment = tmp_path / "installed"
    created = subprocess.run(
        [
            uv,
            "venv",
            "--offline",
            "--python",
            sys.executable,
            str(environment),
        ],
        capture_output=True,
        text=True,
    )
    assert created.returncode == 0, created.stdout + created.stderr
    python = environment / "bin" / "python"
    installed = subprocess.run(
        [
            uv,
            "pip",
            "install",
            "--offline",
            "--no-deps",
            "--python",
            str(python),
            str(wheel),
        ],
        capture_output=True,
        text=True,
    )
    assert installed.returncode == 0, installed.stdout + installed.stderr
    # Share third-party dependencies from the verified project environment. The
    # child venv's real installed riskonomix package takes precedence, and adding this
    # directory does not execute the parent's editable-install .pth file.
    child_site = (
        environment
        / "lib"
        / f"python{sys.version_info.major}.{sys.version_info.minor}"
        / "site-packages"
    )
    dependency_site = Path(np.__file__).resolve().parent.parent
    (child_site / "verified_dependencies.pth").write_text(str(dependency_site) + "\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    conventional_config(outside)
    # Conventional-only execution exercises installed resources, CLI-independent
    # APIs, ledger valuation, and rendering without another generator calibration.
    script = """
import json
from importlib.util import find_spec
assert find_spec("sksurv") is None
assert find_spec("sklearn") is not None
assert find_spec("pyarrow") is None
from pathlib import Path
import riskonomix
from riskonomix import Study, StudyResults
from riskonomix.prediction import Endpoint, binary_auc, harrell_c_index
endpoints = [
    Endpoint('event', 'incident', 2.0, 0.8),
    Endpoint('short', 'incomplete', 4.0, 0.0),
    Endpoint('control', 'event_free', 10.0, 0.0),
]
assert harrell_c_index(endpoints, [0.8, 0.9, 0.1]) == 0.5
assert binary_auc(endpoints, [0.8, 0.9, 0.1]) == 1.0
study = Study.from_toml('config/verification/sanity_check.toml', overrides={
    'clinical_calibration.reference_tumors': 400,
    'detection_calibration.reference_histories': 1000,
    'detection_calibration.validation_histories': 1000,
    'population.calibration_n': 1, 'population.validation_n': 1,
    'population.cohort_n': 2, 'population.replications': 2,
    'execution.workers': 1, 'execution.progress': False,
    'execution.use_cache': False, 'execution.output_root': 'output',
    'presentation.render': True,
})
results = study.run()
saved = StudyResults.load(results.output_dir)
provenance = json.loads((saved.output_dir / 'metadata/provenance.json').read_text())
assert provenance['repository'] is None
assert len(saved.summary()) == 1
assert len(saved.histories()) == 4
assert (saved.output_dir / 'report.html').is_file()
print(json.dumps({'package': str(Path(riskonomix.__file__).resolve()), 'output': str(saved.output_dir)}))
"""
    executed = subprocess.run(
        [str(python), "-I", "-c", script], cwd=outside, capture_output=True, text=True
    )
    assert executed.returncode == 0, executed.stdout + executed.stderr
    info = json.loads(executed.stdout.strip().splitlines()[-1])
    assert Path(info["package"]).is_relative_to(environment)
    assert not Path(info["package"]).is_relative_to(REPO)
    assert Path(info["output"]).is_relative_to(outside)
    bundle = Path(info["output"])
    before = artifact_hashes(bundle)
    inspected = subprocess.run(
        [str(environment / "bin" / "riskonomix"), "inspect", str(bundle)],
        cwd=outside,
        capture_output=True,
        text=True,
    )
    assert inspected.returncode == 0, inspected.stdout + inspected.stderr
    inspection = json.loads(inspected.stdout)
    assert inspection["checks"] == "passed"
    assert inspection["retained_women"] == 4
    assert inspection["evaluation_branches"] == 4
    assert inspection["calibration"] == []
    assert artifact_hashes(bundle) == before
    # Reconcile even with Python assertions disabled in an installed package.
    clinical = pl.read_parquet(bundle / "tables/clinical_outcomes.parquet")
    clinical[0, "screens"] += 1
    clinical.write_parquet(bundle / "tables/clinical_outcomes.parquet")
    refresh_manifest(bundle)
    before = artifact_hashes(bundle)
    rejected = subprocess.run(
        [str(python), "-I", "-O", "-m", "riskonomix.cli", "inspect", str(bundle)],
        cwd=outside,
        capture_output=True,
        text=True,
    )
    assert rejected.returncode == 1
    assert "Screen results do not reconcile" in rejected.stderr
    assert "Traceback" not in rejected.stderr
    assert artifact_hashes(bundle) == before


def test_report_regeneration_keeps_failure_history(
    workflow_case: WorkflowCase,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from riskonomix.persistence import stage_status

    root = tmp_path / "portable run"
    shutil.copytree(workflow_case.results.output_dir, root)
    stage_status(root, "presentation", "failed", "Previous rendering attempt failed")
    refresh_manifest(root)
    before = numerical_hashes(root)
    monkeypatch.setattr(orchestration, "prepare_histories", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "rng_for", unexpected_scientific_work)
    loaded = StudyResults.load(root)
    report = loaded.render_report()
    assert report is not None
    saved_status = read_json(root / "metadata" / "stage_statuses.json")["presentation"]
    assert saved_status["status"] == "complete"
    assert saved_status["previous_failures"] == ["Previous rendering attempt failed"]
    assert numerical_hashes(root) == before
    assert (root / "metadata").is_dir()
    inventory = StudyResults.load(root).artifact_inventory()
    assert "metadata/config.json" in inventory["path"].to_list()
    assert loaded.render_report() is not None
    assert numerical_hashes(root) == before
    StudyResults.load(root)


def artifact_hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*")
        if path.is_file()
    }


def test_inspect_saved_bundle_without_changes_or_scientific_work(
    workflow_case: WorkflowCase,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import riskonomix.randomness as randomness

    root = workflow_case.results.output_dir
    before = artifact_hashes(root)
    for name in (
        "prepare_histories",
        "fit_cures",
        "_clinical_chunk",
        "rng_for",
        "cache_read",
        "_prediction_rows",
        "value_ledgers",
        "analyze_outcomes",
    ):
        monkeypatch.setattr(orchestration, name, unexpected_scientific_work)
    monkeypatch.setattr(randomness, "rng_for", unexpected_scientific_work)
    monkeypatch.setattr(Study, "prepare", unexpected_scientific_work)
    monkeypatch.setattr(Study, "run", unexpected_scientific_work)
    monkeypatch.setattr(PreparedStudy, "run", unexpected_scientific_work)
    monkeypatch.setattr(StudyResults, "render_report", unexpected_scientific_work)
    monkeypatch.setattr(
        orchestration.GaussianCIndexGenerator, "fit", unexpected_scientific_work
    )
    assert main(["inspect", str(root)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    summary = json.loads(captured.out)
    assert summary == inspect_bundle(root)
    assert summary["checks"] == "passed"
    assert summary["retained_women"] == 620
    assert summary["evaluation_branches"] == 40
    assert len(summary["calibration"]) == 2
    assert set(summary["average_cohort_screen_results"]) == {A, B}
    assert (
        summary["summary"]
        == workflow_case.results.summary()[
            ["strategy", "cost", "qaly", "life_years"]
        ].to_dicts()
    )
    assert artifact_hashes(root) == before


@pytest.mark.parametrize(
    "damage", ["missing", "incomplete", "checksum", "json", "parquet"]
)
def test_inspect_missing_incomplete_and_corrupted_bundles(
    workflow_case: WorkflowCase,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    damage: str,
) -> None:
    root = tmp_path / "saved bundle"
    if damage == "incomplete":
        shutil.copytree(workflow_case.prepared.output_dir, root)
        diagnostic = "clinical_outcomes"
    elif damage == "missing":
        diagnostic = "manifest.json"
    else:
        shutil.copytree(workflow_case.results.output_dir, root)
        if damage == "json":
            (root / "metadata/config.json").write_text("{")
            refresh_manifest(root)
            diagnostic = "JSON"
        elif damage == "parquet":
            (root / "tables/clinical_outcomes.parquet").write_bytes(b"invalid parquet")
            # Update only its hash to exercise the reader past the integrity check.
            manifest_path = root / "metadata/manifest.json"
            manifest = read_json(manifest_path)
            for item in manifest["artifacts"]:
                if item["path"] == "tables/clinical_outcomes.parquet":
                    item["sha256"] = hashlib.sha256(b"invalid parquet").hexdigest()
                    item["bytes"] = len(b"invalid parquet")
            manifest_path.write_text(json.dumps(manifest))
            diagnostic = "Parquet"
        else:
            (root / "tables/summary.parquet").write_bytes(b"corrupted")
            diagnostic = "checksum mismatch"
    before = artifact_hashes(root)
    assert main(["inspect", str(root)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Inspection failed" in captured.err
    assert diagnostic.lower() in captured.err.lower()
    assert "Traceback" not in captured.err
    assert artifact_hashes(root) == before


@pytest.mark.parametrize(
    ("table", "column", "value", "diagnostic"),
    [
        ("histories", "role", "unexpected", "population counts"),
        ("clinical_outcomes", "strategy", "unexpected", "pair every evaluation"),
        ("clinical_outcomes", "screens", -1, "Screen results"),
        ("health_intervals", "end", 1000, "Health intervals exceed"),
        ("health_intervals", "woman_id", "unknown", "lack a clinical branch"),
        ("resource_events", "time", 1000, "Resource events exceed"),
        ("resource_events", "woman_id", "unknown", "lack a clinical branch"),
        ("health_intervals", "end", None, "Health intervals exceed"),
        ("clinical_outcomes", "screens", None, "Screen results do not reconcile"),
        ("patient_outcomes", "cost", -1, "reconcile with cost"),
        (
            "patient_outcomes",
            "cost_undiscounted",
            -1,
            "reconcile with cost_undiscounted",
        ),
        ("calibration", "success", False, "unsuccessful fits"),
        ("calibration", "achieved", -1, "fit tolerance"),
    ],
)
def test_inspect_rejects_inconsistent_results_even_with_valid_hashes(
    workflow_case: WorkflowCase,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    table: str,
    column: str,
    value: Any,
    diagnostic: str,
) -> None:
    root = tmp_path / "inconsistent"
    shutil.copytree(workflow_case.results.output_dir, root)
    path = root / "tables" / f"{table}.parquet"
    rows = pl.read_parquet(path)
    rows[0, column] = value
    rows.write_parquet(path)
    refresh_manifest(root)
    before = artifact_hashes(root)
    assert main(["inspect", str(root)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert diagnostic.lower() in captured.err.lower()
    assert artifact_hashes(root) == before


def test_clinical_fit_failure_preserves_diagnostics_before_histories(tmp_path):
    study = Study.from_toml(
        CONFIG,
        overrides={
            "clinical_calibration.reference_tumors": 1,
            "execution.output_root": str(tmp_path),
            "execution.use_cache": False,
            "execution.progress": False,
        },
    )
    with pytest.raises(
        StageError, match="Undefined clinical cure calibration"
    ) as failure:
        study.prepare()
    result = StudyResults.load(failure.value.output_dir)
    rows = result.clinical_calibration()
    assert len(rows) == 200 and not rows["success"].all()
    assert rows.filter(~pl.col("success"))["cure"].is_null().all()
    assert rows.filter(~pl.col("success"))["reason"].is_not_null().all()
    statuses = read_json(result.output_dir / "metadata/stage_statuses.json")
    assert statuses["inputs"]["status"] == "complete"
    assert statuses["clinical_calibration"]["status"] == "failed"
    assert not (result.output_dir / "tables/histories.parquet").exists()


def test_invalid_input_selection_preserves_failed_stage(tmp_path):
    study = Study.from_toml(
        CONFIG,
        overrides={
            "inputs.directory": str(tmp_path / "absent"),
            "execution.output_root": str(tmp_path / "out"),
        },
    )
    with pytest.raises(StageError, match="inputs failed") as failure:
        study.prepare()
    root = failure.value.output_dir
    StudyResults.load(root)
    assert (
        read_json(root / "metadata/stage_statuses.json")["inputs"]["status"] == "failed"
    )


def test_inspection_rejects_unsupported_bundle_version(workflow_case, tmp_path):
    root = tmp_path / "old"
    shutil.copytree(workflow_case.results.output_dir, root)
    path = root / "metadata/manifest.json"
    data = read_json(path)
    data["schema_version"] = 1
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Unsupported bundle schema"):
        StudyResults.load(root)


@pytest.mark.parametrize("damage", ["mixture", "episode", "order"])
def test_inspection_checks_new_clinical_artifacts(workflow_case, tmp_path, damage):
    root = tmp_path / damage
    shutil.copytree(workflow_case.results.output_dir, root)
    table = "clinical_calibration" if damage == "mixture" else "resource_events"
    path = root / "tables" / f"{table}.parquet"
    frame = pl.read_parquet(path)
    if damage == "mixture":
        frame[0, "residual"] = 10.0
    elif damage == "episode":
        frame[0, "episode_id"] = 10000
    else:
        frame[0, "boundary_order"] = 0
    frame.write_parquet(path)
    refresh_manifest(root)
    before = artifact_hashes(root)
    with pytest.raises(
        ValueError,
        match={
            "mixture": "mixture residuals",
            "episode": "unknown episode",
            "order": "event ordering",
        }[damage],
    ):
        inspect_bundle(root)
    assert artifact_hashes(root) == before


def test_inspection_accepts_screen_and_terminal_diagnosis_before_same_boundary_death(
    tmp_path,
):
    from riskonomix.inspection import _inspect_event_order
    from riskonomix.persistence import save_table

    key = {"replication": 0, "woman_id": "fixture", "strategy": A}
    logs = pl.DataFrame(
        [
            {
                **key,
                "time": 1.0,
                "episode_id": 0,
                "boundary_order": 2,
                "event": "screen",
            },
            {
                **key,
                "time": 1.0,
                "episode_id": 0,
                "boundary_order": 4,
                "event": "diagnosis",
            },
            {
                **key,
                "time": 1.0,
                "episode_id": 0,
                "boundary_order": 5,
                "event": "death",
                "cause": "cancer",
            },
        ]
    )
    resources = pl.DataFrame(
        [
            {
                **key,
                "time": 1.0,
                "episode_id": 0,
                "boundary_order": 1,
                "resource": "screening",
            },
            {
                **key,
                "time": 1.0,
                "episode_id": 0,
                "boundary_order": 3,
                "resource": "workup_true",
            },
            {
                **key,
                "time": 1.0,
                "episode_id": 0,
                "boundary_order": 6,
                "resource": "terminal",
            },
        ]
    )
    clinical = pl.DataFrame([{**key, "end_time": 1.0, "death_cause": "cancer"}])
    (tmp_path / "tables").mkdir()
    save_table(tmp_path, "clinical_events", logs)
    (tmp_path / "metadata").mkdir()
    (tmp_path / "metadata/provenance.json").write_text(
        json.dumps({"run_id": "fixture"})
    )
    result = StudyResults(tmp_path)
    _inspect_event_order(result, clinical, resources, {"fixture": {0}})
    resources[0, "boundary_order"] = 7
    with pytest.raises(ValueError, match="Living events must precede"):
        _inspect_event_order(result, clinical, resources, {"fixture": {0}})


def test_prepared_run_validates_changed_detection_inputs_before_clinical_work(
    workflow_case, tmp_path
):
    from riskonomix.inputs import data_directory

    root = tmp_path / "inputs"
    shutil.copytree(data_directory("processed"), root)
    target = root / "screening.csv"
    target.write_bytes(target.read_bytes() + b"invalid")
    with pytest.raises(StageError, match="inputs failed: Input checksum") as failure:
        workflow_case.prepared.run(
            overrides={
                "inputs.directory": str(root),
                "execution.output_root": str(tmp_path / "out"),
            }
        )
    saved = failure.value.output_dir
    assert (
        read_json(saved / "metadata/stage_statuses.json")["inputs"]["status"]
        == "failed"
    )
    assert not (saved / "tables/clinical_outcomes.parquet").exists()


def test_detection_reuse_and_read_only_accessors(workflow_case, monkeypatch):
    case = workflow_case
    monkeypatch.setattr(orchestration, "fit_detection", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "fit_cures", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "simulate_branch", unexpected_scientific_work)
    reused = case.study.run()
    for name in ("detection_calibration", "detection_validation", "detection_curves"):
        assert_frame_equal(
            case.results.table(name), reused.table(name), check_exact=True
        )
    assert len(reused.detection_calibration()) == 64
    assert len(reused.detection_validation()) == 64
    inspect_bundle(reused.output_dir)
    assert reused.render_report() is not None


def test_utility_only_override_reuses_clinical_and_detection(
    workflow_case, monkeypatch
):
    case = workflow_case
    monkeypatch.setattr(orchestration, "fit_detection", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "fit_cures", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "simulate_branch", unexpected_scientific_work)
    values = [v * 0.9 for v in case.study.settings.economics.utility_values]
    result = case.prepared.run(overrides={"economics.utility_values": values})
    assert_frame_equal(
        case.results.table("clinical_outcomes"),
        result.table("clinical_outcomes"),
        check_exact=True,
    )
    assert (result.summary()["qaly"] < case.results.summary()["qaly"]).all()
    inspect_bundle(result.output_dir)


def test_detection_failure_preserves_diagnostics(workflow_case, tmp_path):
    overrides = {
        **workflow_case.overrides,
        "execution.output_root": str(tmp_path),
        "detection_calibration.reference_histories": 1,
        "detection_calibration.validation_histories": 1,
    }
    with pytest.raises(StageError, match="detection_calibration failed") as failure:
        Study.from_toml(workflow_case.source, overrides=overrides).prepare()
    result = StudyResults.load(failure.value.output_dir)
    assert not result.detection_calibration()["calculation_defined"].all()
    assert (
        read_json(result.output_dir / "metadata/stage_statuses.json")[
            "detection_calibration"
        ]["status"]
        == "failed"
    )
    assert not (result.output_dir / "tables/histories.parquet").exists()


def test_inspection_detects_falsely_claimed_detection_match(workflow_case, tmp_path):
    root = tmp_path / "bundle"
    shutil.copytree(workflow_case.results.output_dir, root)
    target = root / "tables/detection_validation.parquet"
    rows = pl.read_parquet(target)
    rows[0, "target_matched"] = not rows[0, "target_matched"]
    rows.write_parquet(target)
    refresh_manifest(root)
    with pytest.raises(ValueError, match="Detection target-matching"):
        inspect_bundle(root)


def test_prepared_study_rejects_changed_metric_library(workflow_case, monkeypatch):
    import riskonomix.prediction as prediction

    real_version = prediction.version
    monkeypatch.setattr(
        prediction,
        "version",
        lambda name: "changed" if name == "numpy" else real_version(name),
    )
    with pytest.raises(ValueError, match="Stale prepared inputs"):
        workflow_case.prepared.run()


def test_gaussian_sweep_varies_only_selected_model_with_equal_base_targets(
    workflow_case,
):
    results = Study.from_toml(
        workflow_case.source,
        overrides={
            **workflow_case.overrides,
            f"models.{B}.definition.target": 0.70,
            f"models.{B}.definition.source.reported_value": 0.70,
            "analyses": ["sensitivity"],
            "sensitivity.areas": ["accuracy"],
            "sensitivity.targets": [0.80],
        },
    ).run()
    sensitivity = results.table("sensitivity")
    assert sensitivity["status"].eq("complete").all()
    for relative in sensitivity["bundle"].unique():
        child = StudyResults.load(results.output_dir / relative)
        config = read_json(child.output_dir / "metadata/config.json")
        models = config["models"]
        assert models[A]["definition"]["target"] == 0.70
        assert models[B]["definition"]["target"] == 0.80
        assert models[B]["definition"]["source"]["reported_value"] == 0.70
        source = read_json(child.output_dir / "metadata/scalar" / B / "metadata.json")
        assert source["definition"]["source"]["reported_value"] == 0.70
        assert any("Synthetic scenario target 0.8" in w for w in source["warnings"])
        assert_frame_equal(results.histories(), child.histories())


def test_three_models_sweep_independently_with_psa_and_portable_reports(
    workflow_case, tmp_path
):
    source = copy_config(tmp_path)
    extra = source.parent.parent / "models/new_predictor.toml"
    extra.write_text(
        'id = "new_predictor"\nlabel = "Third illustrative predictor"\n'
        'noise_identity = "independent_third"\norigin = "illustrative"\n'
        + scalar_specification("cindex", 0.68)
    )
    source.write_text(
        source.read_text()
        .replace(
            f'"../models/{B}/model.toml"]',
            f'"../models/{B}/model.toml", "../models/new_predictor.toml"]',
        )
        .replace(f'reference = "{A}"', f'reference = "{B}"')
        .replace("analyses = []", 'analyses = "all"')
    )
    study = Study.from_toml(
        source,
        overrides={
            **workflow_case.overrides,
            "analyses": "all",
            "psa.draws": 7,
            "sensitivity.areas": ["accuracy"],
            "sensitivity.targets": [0.72],
            "execution.output_root": str(tmp_path / "out"),
            "presentation.render": True,
            "presentation.figure_dpi": 40,
        },
    )
    prepared = study.prepare()
    result = prepared.run()
    assert result.output_dir == tmp_path / "out/sanity_check"
    assert set(result.summary()["strategy"]) == {A, B, "new_predictor"}
    assert len(result.table("psa_strategy_outcomes")) == 21
    sensitivity = result.table("sensitivity")
    assert sensitivity["status"].eq("complete").all()
    assert set(sensitivity["varied_model_id"]) == {A, "new_predictor"}
    report = (result.output_dir / "report.html").read_text()
    for row in sensitivity.unique("bundle").to_dicts():
        child = StudyResults.load(result.output_dir / row["bundle"])
        assert f"{row['bundle']}/report.html" in report
        assert len(child.table("psa_draws")) == 7
        assert_frame_equal(result.histories(), child.histories())
        config = read_json(child.output_dir / "metadata/config.json")
        assert config["analyses"] == ["valuation_psa"]
        assert (
            child.output_dir / f"metadata/configuration/models/{A}/model.toml"
        ).exists()
        for model in study.settings.models:
            target = config["models"][model]["definition"]["target"]
            expected = (
                0.72
                if model == row["varied_model_id"]
                else study.settings.model_definition(model).model_dump()["target"]
            )
            assert target == expected
            if model != row["varied_model_id"]:
                assert_frame_equal(
                    result.table("predictions").filter(pl.col("model_id") == model),
                    child.table("predictions").filter(pl.col("model_id") == model),
                )
        assert inspect_bundle(child.output_dir)["checks"] == "passed"
    reverse = prepared.run(
        overrides={
            "strategies": list(reversed(study.settings.strategies)),
            "execution.workers": 2,
            "execution.chunk_size": 7,
            "execution.output_root": str(tmp_path / "reversed"),
            "analyses": [],
            "presentation.render": False,
        }
    )
    for name in ("predictions", "clinical_outcomes", "summary"):
        keys = [
            key
            for key in ("model_id", "strategy", "role", "replication", "woman_id")
            if key in result.table(name).columns
        ]
        assert_frame_equal(
            result.table(name).sort(keys), reverse.table(name).sort(keys)
        )
    assert inspect_bundle(result.output_dir)["checks"] == "passed"


@pytest.mark.parametrize("allocation_enabled", [False, True])
def test_auc_experiment_reuses_cards_and_histories_with_conventional_comparator(
    workflow_case, tmp_path, allocation_enabled
):
    source = copy_config(tmp_path)
    for key, target in ((A, 0.70), (B, 0.75)):
        card = source.parent.parent / "models" / key / "model.toml"
        card.write_text(card.read_text() + "\n" + scalar_specification("auc", target))
    source.write_text(
        source.read_text()
        .replace('method = "cindex"', 'method = "auc"')
        .replace("comparators = []", 'comparators = ["conventional"]')
    )
    result = Study.from_toml(
        source,
        overrides={
            **workflow_case.overrides,
            "execution.output_root": str(tmp_path / "out"),
            "analyses": "all",
            "sensitivity.areas": ["accuracy"],
            "sensitivity.targets": [0.70],
            "psa.draws": 5,
            "presentation.render": True,
            "presentation.figure_dpi": 40,
            "prediction.age_density_allocation.enabled": allocation_enabled,
        },
    ).run()
    assert set(result.summary()["strategy"]) == {A, B, "conventional"}
    assert set(result.table("calibration")["generator"]) == {"gaussian_auc"}
    assert result.table("sensitivity")["status"].eq("complete").all()
    assert_frame_equal(
        result.histories().filter(pl.col("role") != "validation"),
        workflow_case.results.histories().filter(pl.col("role") != "validation"),
    )
    assert result.table("validation").is_empty()
    assert inspect_bundle(result.output_dir)["checks"] == "passed"
    if allocation_enabled:
        assert not result.table("allocation_diagnostics").is_empty()
        assert (
            "Age and density allocation"
            in (result.output_dir / "report.html").read_text()
        )


def test_published_replacement_stale_handles_and_failed_rerun_preservation(
    workflow_case, tmp_path, monkeypatch
):
    import riskonomix.report

    overrides = {"execution.output_root": str(tmp_path)}
    first = workflow_case.prepared.run(overrides=overrides)
    second = workflow_case.prepared.run(overrides=overrides)
    assert first.output_dir == second.output_dir == tmp_path / "sanity_check"
    assert first.run_id != second.run_id
    for accessor in (
        first.summary,
        first.histories,
        first.artifact_inventory,
        first.render_report,
    ):
        with pytest.raises(ValueError, match="Stale result handle"):
            accessor()
    before = artifact_hashes(second.output_dir)
    monkeypatch.setattr(riskonomix.report, "render_report", unexpected_scientific_work)
    failed = workflow_case.prepared.run(
        overrides={**overrides, "presentation.render": True}
    )
    assert failed.output_dir.parent == tmp_path / ".work/sanity_check"
    assert failed.table("summary").height == 2
    assert artifact_hashes(second.output_dir) == before
    assert second.summary().height == 2
    unrelated = workflow_case.prepared.run(
        overrides={**overrides, "study_name": "another_experiment"}
    )
    assert unrelated.output_dir == tmp_path / "another_experiment"
    assert artifact_hashes(second.output_dir) == before


def test_enabled_roc_allocation_persists_once_across_workers_policies_and_relocation(
    roc_case, tmp_path, monkeypatch
):
    study = Study.from_toml(
        roc_case.source,
        overrides={
            **roc_case.overrides,
            "analyses": [],
            "prediction.age_density_allocation.enabled": True,
            "prediction.age_density_allocation.density_effect": {
                "A": 0,
                "B": 0.2,
                "C": 0.4,
                "D": 0.6,
            },
            "execution.output_root": str(tmp_path / "first"),
        },
    )
    prepared = study.prepare()
    result = prepared.run()
    original = roc_case.results.table("predictions")
    final = result.table("predictions")
    assert_frame_equal(result.histories(), roc_case.results.histories())
    assert_series_equal(final["original_score"], original["score"], check_names=False)
    assert not final["score"].equals(final["original_score"])
    check = result.table("allocation_diagnostics")
    assert check["original_auc"].equals(check["final_auc"])
    assert inspect_bundle(result.output_dir)["checks"] == "passed"
    repeated = prepared.run(
        overrides={
            "execution.workers": 2,
            "execution.chunk_size": 7,
            "execution.use_cache": False,
            "execution.output_root": str(tmp_path / "workers"),
        }
    )
    for table in (
        "predictions",
        "allocation_diagnostics",
        "allocation_subgroups",
        "clinical_outcomes",
    ):
        assert_frame_equal(result.table(table), repeated.table(table), check_exact=True)
    monkeypatch.setattr(orchestration, "_prediction_rows", unexpected_scientific_work)
    policy = prepared.run(
        overrides={
            "screening.percentiles": [0.3, 0.5],
            "execution.output_root": str(tmp_path / "policy"),
        }
    )
    assert_series_equal(final["score"], policy.table("predictions")["score"])
    moved = tmp_path / "relocated"
    shutil.copytree(result.output_dir, moved)
    monkeypatch.setattr(orchestration, "rng_for", unexpected_scientific_work)
    monkeypatch.setattr(orchestration, "allocate_scores", unexpected_scientific_work)
    before = numerical_hashes(moved)
    loaded = StudyResults.load(moved)
    assert loaded.render_report() is not None
    assert numerical_hashes(moved) == before
    assert inspect_bundle(moved)["checks"] == "passed"
    assert "Age and density allocation" in (moved / "report.html").read_text()


def test_cindex_allocation_tunes_replications_keeps_validation_independent(
    workflow_case, tmp_path
):
    study = Study.from_toml(
        workflow_case.source,
        overrides={
            **workflow_case.overrides,
            "population.cohort_n": 300,
            "prediction.age_density_allocation.enabled": True,
            "prediction.age_density_allocation.tolerance": 0.02,
            "prediction.age_density_allocation.density_effect": {
                "A": 0,
                "B": 0.2,
                "C": 0.4,
                "D": 0.6,
            },
            "execution.output_root": str(tmp_path),
        },
    )
    result = study.run()
    diagnostics = result.table("allocation_diagnostics")
    assert diagnostics.filter(pl.col("tuned"))["target_matched"].all()
    for key in (A, B):
        rows = diagnostics.filter(pl.col("model_id") == key)
        validation = rows.filter(pl.col("role") == "validation").row(0, named=True)
        calibration = rows.filter(pl.col("role") == "calibration").row(0, named=True)
        assert validation["coefficient"] == calibration["coefficient"]
        assert validation["evaluations"] == 1
        assert not validation["tuned"]
        assert validation["bootstrap_samples"] == 8
    assert inspect_bundle(result.output_dir)["checks"] == "passed"


def test_allocation_failure_preserves_closest_scores_and_previous_publication(
    workflow_case, tmp_path
):
    previous = workflow_case.prepared.run(
        overrides={"execution.output_root": str(tmp_path)}
    )
    before = artifact_hashes(previous.output_dir)
    study = Study.from_toml(
        workflow_case.source,
        overrides={
            **workflow_case.overrides,
            "execution.output_root": str(tmp_path),
            "prediction.age_density_allocation.enabled": True,
            "prediction.age_density_allocation.coefficient_upper": 0.00000001,
            "prediction.age_density_allocation.tolerance": 1e-12,
            "prediction.age_density_allocation.max_iterations": 4,
        },
    )
    with pytest.raises(StageError, match="Allocation calibration failed") as failure:
        study.run()
    partial = StudyResults.load(failure.value.output_dir)
    assert not partial.table("predictions").is_empty()
    assert not partial.table("allocation_traces").is_empty()
    assert not partial.table("allocation_diagnostics")["target_matched"][0]
    assert (
        read_json(partial.output_dir / "metadata/stage_statuses.json")["predictions"][
            "status"
        ]
        == "failed"
    )
    assert artifact_hashes(previous.output_dir) == before


def test_disabled_allocation_consumes_no_draws_and_reuses_original_dependencies(
    workflow_case, tmp_path, monkeypatch
):
    before = fingerprints(workflow_case.study.settings)
    study = Study.from_toml(
        workflow_case.source,
        overrides={
            **workflow_case.overrides,
            "prediction.age_density_allocation.beta_age": 100,
            "prediction.age_density_allocation.seed": 19,
            "execution.output_root": str(tmp_path),
        },
    )
    assert fingerprints(study.settings) == before
    prepared = study.prepare()
    real_rng = orchestration.rng_for

    def guarded_rng(seed, *keys):
        assert "prediction_allocation_v1" not in keys
        return real_rng(seed, *keys)

    monkeypatch.setattr(orchestration, "rng_for", guarded_rng)
    result = prepared.run(overrides={"execution.use_cache": False})
    assert_frame_equal(
        result.table("predictions"),
        workflow_case.results.table("predictions"),
        check_exact=True,
    )
    assert_frame_equal(
        result.table("clinical_outcomes"),
        workflow_case.results.table("clinical_outcomes"),
        check_exact=True,
    )


def test_general_scenarios_reuse_saved_stages_without_cache(
    workflow_case, tmp_path, monkeypatch
):
    """Disease rebuilds; treatment refits cure; utility revalues; accuracy only screens its model."""
    calls = Counter()
    for name in ("_prepare_cures", "_prepare_detection", "prepare_histories"):
        original = getattr(orchestration, name)

        def counted(*args, _name=name, _original=original, **kwargs):
            calls[_name] += 1
            return _original(*args, **kwargs)

        monkeypatch.setattr(orchestration, name, counted)
    simulate = orchestration.simulate_branch
    branch_calls = []

    def branch(*args, **kwargs):
        branch_calls.append((args[4].study_name, args[1]))
        return simulate(*args, **kwargs)

    monkeypatch.setattr(orchestration, "simulate_branch", branch)
    result = workflow_case.prepared.run(
        overrides={
            "analyses": ["valuation_psa", "sensitivity"],
            "psa.draws": 3,
            "execution.use_cache": False,
            "execution.output_root": str(tmp_path / "out"),
            "sensitivity.disease_tests": ["growth_mean"],
            "sensitivity.disease_factors": [1.2],
            "sensitivity.treatment_tests": ["all"],
            "sensitivity.treatment_factors": [0.8],
            "sensitivity.quality_of_life_tests": ["screening"],
            "sensitivity.procedure_loss_factors": [0.5],
            "sensitivity.accuracy_changes": [0.05],
        }
    )
    catalog = read_json(result.output_dir / "metadata/sensitivity_catalog.json")
    assert len(catalog) == 5
    assert {row["status"] for row in catalog} == {"complete"}
    assert calls == {
        "_prepare_cures": 2,
        "_prepare_detection": 1,
        "prepare_histories": 1,
    }
    assert_frame_equal(
        result.summary(), workflow_case.results.summary(), check_exact=True
    )
    for row in catalog[1:]:
        child = StudyResults.load(result.output_dir / row["bundle"])
        config = read_json(child.output_dir / "metadata/config.json")
        assert config["analyses"] == ["valuation_psa"]
        assert config[
            "population"
        ] == workflow_case.study.settings.population.model_dump(mode="json")
        assert_frame_equal(
            child.table("psa_draws"), result.table("psa_draws"), check_exact=True
        )
        assert (
            config["models"][A]
            == read_json(result.output_dir / "metadata/config.json")["models"][A]
        )
        if row["area"] != "disease":
            assert_frame_equal(child.histories(), result.histories(), check_exact=True)
            assert_frame_equal(
                child.table("detection_calibration"),
                result.table("detection_calibration"),
                check_exact=True,
            )
        else:
            assert not child.histories().equals(result.histories())
            assert (
                config["models"]
                == read_json(result.output_dir / "metadata/config.json")["models"]
            )
        if row["area"] == "quality_of_life":
            assert not [call for call in branch_calls if call[0] == row["run_id"]]
            for name in (
                "clinical_outcomes",
                "resource_events",
                "health_intervals",
                "harms",
                "predictions",
            ):
                assert_frame_equal(
                    child.table(name), result.table(name), check_exact=True
                )
        if row["area"] == "accuracy":
            assert {
                strategy for run, strategy in branch_calls if run == row["run_id"]
            } == {B}
            assert_frame_equal(
                child.table("predictions").filter(pl.col("model_id") == A),
                result.table("predictions").filter(pl.col("model_id") == A),
                check_exact=True,
            )
        assert inspect_bundle(child.output_dir)["checks"] == "passed"
    assert inspect_bundle(result.output_dir)["checks"] == "passed"
    moved = tmp_path / "relocated"
    shutil.move(result.output_dir, moved)
    for name in (
        "prepare_histories",
        "_fit_models",
        "fit_cures",
        "fit_detection",
        "simulate_branch",
        "noise_for",
        "rng_for",
    ):
        monkeypatch.setattr(orchestration, name, unexpected_scientific_work)
    before = numerical_hashes(moved)
    loaded = StudyResults.load(moved)
    assert loaded.render_report() is not None
    assert numerical_hashes(moved) == before
    assert inspect_bundle(moved)["checks"] == "passed"
    document = (moved / "report.html").read_text()
    assert all(
        title in document
        for title in (
            "Tumor growth and disease development",
            "Treatment effectiveness",
            "Quality of life",
            "AI risk-score performance",
        )
    )
    assert "price uncertainty conditional on" in document


def test_roc_sensitivity_derived_inputs_and_relocated_reports(
    workflow_case, tmp_path, monkeypatch
):
    source = copy_config(tmp_path, ROC)
    study = Study.from_toml(
        source,
        overrides={
            **workflow_case.overrides,
            "analyses": ["valuation_psa", "sensitivity"],
            "psa.draws": 3,
            "sensitivity.areas": ["accuracy"],
            "sensitivity.accuracy_changes": [-0.05, 0, 0.05],
            "execution.output_root": str(tmp_path / "out"),
        },
    )
    result = study.run()
    catalog = read_json(result.output_dir / "metadata/sensitivity_catalog.json")
    assert all(row["status"] == "complete" for row in catalog)
    for row in catalog[1:]:
        child = StudyResults.load(result.output_dir / row["bundle"])
        assert_frame_equal(result.histories(), child.histories(), check_exact=True)
        assert_frame_equal(
            result.table("psa_draws"), child.table("psa_draws"), check_exact=True
        )
        assert_frame_equal(
            result.table("predictions").filter(pl.col("model_id") == C),
            child.table("predictions").filter(pl.col("model_id") == C),
            check_exact=True,
        )
        folder = child.output_dir / "metadata/roc" / D
        assert (folder / "source.csv").read_bytes() == (
            result.output_dir / "metadata/roc" / D / "source.csv"
        ).read_bytes()
        if row["run_id"] != "baseline":
            assert (folder / "derived.csv").exists()
            metadata = read_json(folder / "metadata.json")
            assert metadata["transformation"]["requested_auc"] == pytest.approx(
                metadata["theoretical_auc"], abs=1e-8
            )
        assert inspect_bundle(child.output_dir)["checks"] == "passed"
    moved = tmp_path / "portable"
    shutil.move(result.output_dir, moved)
    shutil.rmtree(source.parent.parent)
    for name in ("prepare_histories", "generator_for", "simulate_branch", "rng_for"):
        monkeypatch.setattr(orchestration, name, unexpected_scientific_work)
    assert StudyResults.load(moved).render_report() is not None
    assert (moved / f"figures/sensitivity_accuracy_{D}.png").is_file()
    for row in catalog[1:]:
        child = StudyResults.load(moved / row["bundle"])
        assert child.render_report() is not None
        assert inspect_bundle(child.output_dir)["checks"] == "passed"
    assert inspect_bundle(moved)["checks"] == "passed"


@pytest.mark.parametrize("failed_stage", ["fitting", "reporting"])
def test_sensitivity_failure_continues_and_preserves_previous_publication(
    workflow_case, tmp_path, monkeypatch, failed_stage
):
    prior = workflow_case.prepared.run(
        overrides={"execution.output_root": str(tmp_path / "out")}
    )
    before = artifact_hashes(prior.output_dir)
    if failed_stage == "fitting":
        original = orchestration._fit_models

        def fail(settings, *args, **kwargs):
            if settings.model_definition(B).model_dump()["target"] == 0.8:
                raise ValueError("Deliberate scenario fitting failure")
            return original(settings, *args, **kwargs)

        monkeypatch.setattr(orchestration, "_fit_models", fail)
    else:
        import riskonomix.report as report

        original_render = report.render_report

        def fail_render(bundle):
            raw = read_json(bundle / "metadata/config.json")
            if raw["models"][B]["definition"]["target"] == 0.8:
                raise ValueError("Deliberate scenario report failure")
            return original_render(bundle)

        monkeypatch.setattr(report, "render_report", fail_render)
    result = workflow_case.prepared.run(
        overrides={
            "execution.output_root": str(tmp_path / "out"),
            "analyses": ["sensitivity"],
            "sensitivity.areas": ["accuracy"],
            "sensitivity.targets": [0.8, 0.70, 1.2],
            "presentation.render": failed_stage == "reporting",
            "presentation.figure_dpi": 40,
        }
    )
    catalog = read_json(result.output_dir / "metadata/sensitivity_catalog.json")
    assert [row["status"] for row in catalog] == [
        "complete",
        "failed",
        "complete",
        "unavailable",
    ]
    assert "Deliberate scenario" in catalog[1]["reason"]
    assert result.output_dir != prior.output_dir
    assert artifact_hashes(prior.output_dir) == before
    assert result.summary().equals(prior.summary())
    assert (
        read_json(result.output_dir / "metadata/stage_statuses.json")["sensitivity"][
            "status"
        ]
        == "failed"
    )
    failed = result.output_dir / catalog[1]["bundle"]
    assert (failed / "metadata/stage_statuses.json").exists()
    if failed_stage == "reporting":
        assert (failed / "tables/summary.parquet").exists()
        assert StudyResults.load(result.output_dir).render_report() is not None
    assert (
        StudyResults.load(result.output_dir / catalog[2]["bundle"]).summary().height
        == 2
    )


def test_sensitivity_with_only_conventional_strategy(workflow_case, tmp_path):
    result = Study.from_toml(
        conventional_config(tmp_path),
        overrides={
            **workflow_case.overrides,
            "analyses": ["sensitivity"],
            "sensitivity.areas": ["quality_of_life", "accuracy"],
            "sensitivity.quality_of_life_tests": ["no_screening_workup"],
            "execution.output_root": str(tmp_path / "out"),
        },
    ).run()
    catalog = read_json(result.output_dir / "metadata/sensitivity_catalog.json")
    assert [row["status"] for row in catalog[:2]] == ["complete", "complete"]
    assert all(
        row["status"] == "unavailable" and "No selected nonreference" in row["reason"]
        for row in catalog[2:]
    )
    assert result.output_dir == tmp_path / "out/sanity_check"
    assert result.table("sensitivity_performance").is_empty()
    assert result.render_report() is not None
    assert inspect_bundle(result.output_dir)["checks"] == "passed"


def test_sensitivity_order_and_worker_independence(workflow_case, tmp_path):
    shared = {
        "analyses": ["valuation_psa", "sensitivity"],
        "psa.draws": 3,
        "sensitivity.areas": ["accuracy"],
        "sensitivity.accuracy_changes": [-0.05, 0.05],
        "screening.percentiles": [0.6, 0.8],
    }
    first = workflow_case.prepared.run(
        overrides={**shared, "execution.output_root": str(tmp_path / "first")}
    )
    second = workflow_case.prepared.run(
        overrides={
            **shared,
            "execution.output_root": str(tmp_path / "second"),
            "execution.workers": 2,
            "execution.chunk_size": 7,
            "strategies": [B, A],
            "sensitivity.accuracy_changes": [0.05, -0.05],
        }
    )
    left = {
        row["scenario_id"]: row
        for row in read_json(first.output_dir / "metadata/sensitivity_catalog.json")
    }
    right = {
        row["scenario_id"]: row
        for row in read_json(second.output_dir / "metadata/sensitivity_catalog.json")
    }
    assert left.keys() == right.keys()
    for key in left:
        assert left[key]["status"] == right[key]["status"] == "complete"
        a = StudyResults.load(first.output_dir / left[key]["bundle"])
        b = StudyResults.load(second.output_dir / right[key]["bundle"])
        assert_frame_equal(
            a.table("predictions").filter(pl.col("model_id") == A),
            first.table("predictions").filter(pl.col("model_id") == A),
            check_exact=True,
        )
        for model in (A, B):
            scores = a.table("predictions").filter(
                (pl.col("model_id") == model) & (pl.col("role") == "calibration")
            )
            thresholds = np.quantile(scores["score"].to_numpy(), [0.6, 0.8])
            assert scores["thresholds"].unique().to_list() == [list(thresholds)]
        for name in (
            "histories",
            "predictions",
            "patient_outcomes",
            "nmb",
            "psa_draws",
        ):
            table = a.table(name)
            order = [
                k
                for k in (
                    "model_id",
                    "strategy",
                    "role",
                    "replication",
                    "woman_id",
                    "wtp",
                    "draw",
                )
                if k in table.columns
            ]
            assert_frame_equal(
                table.sort(order), b.table(name).sort(order), check_exact=True
            )


@pytest.mark.parametrize("method", ["cindex", "auc", "roc"])
@pytest.mark.parametrize("scale_kind", ["logitnormal", "logitnormal_mixture"])
def test_hard_cutoffs_reuse_preparation_and_saved_scores(
    workflow_case, tmp_path, monkeypatch, method, scale_kind
):
    from test_score_scale import MIXTURE

    scale = (
        MIXTURE
        if scale_kind == "logitnormal_mixture"
        else {"kind": "logitnormal", "logit_mean": -4, "logit_sd": 0.8}
    )
    source = copy_config(tmp_path, ROC if method == "roc" else SANITY)
    keys = (C, D) if method == "roc" else (A, B)
    if method == "auc":
        for key, target in ((A, 0.70), (B, 0.75)):
            card = source.parent.parent / "models" / key / "model.toml"
            card.write_text(
                card.read_text() + "\n" + scalar_specification("auc", target)
            )
        source.write_text(
            source.read_text().replace('method = "cindex"', 'method = "auc"')
        )
    overrides = {
        **workflow_case.overrides,
        "analyses": ["valuation_psa"],
        "psa.draws": 3,
        "presentation.figure_dpi": 40,
        "prediction.age_density_allocation.enabled": method != "cindex",
        "prediction.age_density_allocation.density_effect": {
            "A": 0,
            "B": 0.2,
            "C": 0.4,
            "D": 0.6,
        },
        "execution.output_root": str(tmp_path / "percentile"),
        **{f"models.{key}.definition.score_scale": scale for key in keys},
    }
    if method == "roc":
        curve = tmp_path / "staircase.csv"
        curve.write_text("fpr,tpr\n0,0\n0,0.2\n0.3,0.5\n0.3,0.7\n1,0.9\n1,1\n")
        overrides[f"models.{C}.definition.curve_path"] = str(curve)
    study = Study.from_toml(source, overrides=overrides)
    prepared = study.prepare()
    baseline = prepared.run()
    monkeypatch.setattr(
        orchestration.GaussianAUCGenerator, "fit", unexpected_scientific_work
    )
    monkeypatch.setattr(
        orchestration.GaussianCIndexGenerator, "fit", unexpected_scientific_work
    )
    monkeypatch.setattr(
        orchestration.ROCCurveGenerator, "construct", unexpected_scientific_work
    )
    hard_overrides = {
        "screening.cutoff_mode": "hard",
        "execution.output_root": str(tmp_path / "hard"),
    }
    hard_prepared = prepared
    if method == "cindex":
        monkeypatch.setattr(
            orchestration, "_prediction_rows", unexpected_scientific_work
        )
    else:
        # Changing the required populations needs preparation again. Native
        # constructions and per-population original scores remain reusable.
        with pytest.raises(ValueError, match="Stale prepared inputs"):
            prepared.run(overrides=hard_overrides)
        hard_prepared = Study.from_toml(
            source, overrides={**overrides, **hard_overrides}
        ).prepare()
        assert {h.role for h in hard_prepared.histories} == {"evaluation"}
    hard = hard_prepared.run(overrides=hard_overrides)
    scores = hard.table("predictions")
    assert scores["native_thresholds"].is_null().all()
    assert scores["thresholds"].unique().to_list() == [[0.017, 0.03]]
    for name in (
        "histories",
        "endpoints",
        "calibration",
        "validation",
        "allocation_diagnostics",
        "psa_draws",
    ):
        before = baseline.table(name)
        if method != "cindex" and "role" in before.columns:
            before = before.filter(pl.col("role") == "evaluation")
        if method != "cindex" and name == "calibration":
            # Construction remains identical; a supplied ROC no longer records
            # a measurement on calibration women when none are needed.
            assert hard.table(name)["n_comparable"].eq(0).all()
            assert hard.table(name)["achieved"].is_null().all()
            before = before.drop("achieved", "sample_counts", "n_comparable")
            after = hard.table(name).drop("achieved", "sample_counts", "n_comparable")
        else:
            after = hard.table(name)
        assert_frame_equal(before, after, check_exact=True)
    baseline_scores = baseline.table("predictions")
    if method != "cindex":
        baseline_scores = baseline_scores.filter(pl.col("role") == "evaluation")
    for name in ("score", "original_score", "native_score", "native_original_score"):
        assert_series_equal(baseline_scores[name], scores[name], check_exact=True)
    clinical = hard.table("clinical_outcomes")
    for row in clinical.iter_rows(named=True):
        assert row["interval_years"] == (
            3 if row["score"] < 0.017 else 2 if row["score"] < 0.03 else 1
        )
    assert inspect_bundle(hard.output_dir)["checks"] == "passed"
    # Fresh preparation reuses native fits, even though the policy has changed.
    fresh = Study.from_toml(
        source,
        overrides={
            **overrides,
            "screening.cutoff_mode": "hard",
            "execution.output_root": str(tmp_path / "fresh"),
        },
    ).run()
    assert_frame_equal(scores, fresh.table("predictions"), check_exact=True)
    switched_back = prepared.run(
        overrides={"execution.output_root": str(tmp_path / "back")}
    )
    assert_frame_equal(
        baseline.table("predictions"),
        switched_back.table("predictions"),
        check_exact=True,
    )
    if method == "roc":
        parallel = hard_prepared.run(
            overrides={
                "screening.cutoff_mode": "hard",
                "execution.workers": 2,
                "execution.chunk_size": 5,
                "execution.output_root": str(tmp_path / "parallel"),
            }
        )
        assert_frame_equal(scores, parallel.table("predictions"), check_exact=True)
        assert_frame_equal(
            hard.table("clinical_events"),
            parallel.table("clinical_events"),
            check_exact=True,
        )
        assert (
            len(
                read_json(hard.output_dir / "metadata/score_scales.json")[0][
                    "roc_atoms"
                ]
            )
            == 3
        )
    moved = tmp_path / "relocated"
    shutil.copytree(hard.output_dir, moved)
    protected = {
        str(p.relative_to(moved)): p.read_bytes()
        for directory in ("tables", "metadata")
        for p in (moved / directory).rglob("*")
        if p.is_file() and p.name not in {"manifest.json", "stage_statuses.json"}
    }
    for name in (
        "prepare_histories",
        "generator_for",
        "noise_for",
        "simulate_branch",
        "rng_for",
    ):
        monkeypatch.setattr(orchestration, name, unexpected_scientific_work)
    StudyResults.load(moved).render_report()
    assert inspect_bundle(moved)["checks"] == "passed"
    document = (moved / "report.html").read_text()
    assert (
        "Hard score cutoffs" in document and "0.017" in document and "0.03" in document
    )
    assert "Effective cutoffs and observed screening bands" in document
    if scale_kind == "logitnormal_mixture":
        assert "Effective normalized component weights" in document
        assert "0.0908603" in document
    assert protected == {name: (moved / name).read_bytes() for name in protected}


@pytest.mark.parametrize("mode", ["percentile", "hard"])
def test_infinite_roc_atom_failure_keeps_completed_native_fits(
    workflow_case, tmp_path, mode
):
    source = copy_config(tmp_path, ROC)
    curve = tmp_path / "vertical.csv"
    curve.write_text("fpr,tpr\n0,0\n0,0.2\n1,1\n")
    study = Study.from_toml(
        source,
        overrides={
            **workflow_case.overrides,
            "analyses": [],
            "screening.cutoff_mode": mode,
            "execution.output_root": str(tmp_path / "failed"),
            f"models.{C}.definition.curve_path": str(curve),
            f"models.{C}.definition.score_scale": {
                "kind": "normal",
                "mean": 0,
                "sd": 1,
            },
        },
    )
    with pytest.raises(StageError, match="infinite score atom") as caught:
        study.prepare()
    saved = caught.value.output_dir
    assert pl.read_parquet(saved / "tables/calibration.parquet").height == 2
    assert pl.read_parquet(saved / "tables/validation.parquet").is_empty()
    assert pl.read_parquet(saved / "tables/roc_vertices.parquet").height == 6
    assert any(
        row["status"] == "failed"
        for row in read_json(saved / "metadata/stage_statuses.json").values()
    )


@pytest.mark.parametrize("failure", [None, "analysis", "presentation"])
def test_application_callbacks_publish_together_and_preserve_failures(
    workflow_case, tmp_path, monkeypatch, failure
):
    from riskonomix.persistence import verify_bundle, write_json

    output = tmp_path / "application"
    order = []

    def analyze(prepared, settings, root):
        assert prepared.histories
        assert settings.reference == A
        assert (root / "tables/patient_outcomes.parquet").exists()
        order.append("analysis")
        write_json(root / "metadata/application_result.json", {"answer": 42})

    def render(root):
        assert read_json(root / "metadata/application_result.json") == {"answer": 42}
        order.append("presentation")
        path = root / "report.html"
        path.write_text("<html><body>42</body></html>")
        return path

    options = {"execution.output_root": str(output), "presentation.render": True}
    original = workflow_case.prepared.run(
        overrides=options, analysis=analyze, renderer=render
    )
    assert order == ["analysis", "presentation"]
    assert original.output_dir == output / "sanity_check"
    verify_bundle(original.output_dir)
    old_id = original.run_id
    if failure:

        def fail(*args):
            raise RuntimeError("application failure")

        result = workflow_case.prepared.run(
            overrides=options,
            analysis=fail if failure == "analysis" else analyze,
            renderer=fail if failure == "presentation" else render,
        )
        assert result.output_dir != original.output_dir
        assert (result.output_dir / "tables/patient_outcomes.parquet").exists()
        assert (
            read_json(result.output_dir / "metadata/stage_statuses.json")[failure][
                "status"
            ]
            == "failed"
        )
        assert StudyResults.load(original.output_dir).run_id == old_id
    else:
        protected = numerical_hashes(original.output_dir)
        monkeypatch.setattr(
            orchestration, "simulate_branch", unexpected_scientific_work
        )
        restored = StudyResults.load(original.output_dir)
        restored.render_report(renderer=render)
        assert numerical_hashes(original.output_dir) == protected
        assert order == ["analysis", "presentation", "presentation"]


def test_application_callbacks_follow_sensitivity_children(workflow_case, tmp_path):
    visited = []
    rendered = []

    def analyze(prepared, settings, root):
        visited.append(settings.study_name)
        (root / "metadata/application.txt").write_text(settings.study_name)

    def render(root):
        name = (root / "metadata/application.txt").read_text()
        rendered.append(name)
        report = root / "report.html"
        report.write_text(name)
        return report

    result = workflow_case.prepared.run(
        overrides={
            "execution.output_root": str(tmp_path),
            "analyses": ["sensitivity"],
            "sensitivity.areas": ["quality_of_life"],
            "sensitivity.quality_of_life_tests": ["no_screening_workup"],
            "presentation.render": True,
        },
        analysis=analyze,
        renderer=render,
    )
    catalog = read_json(result.output_dir / "metadata/sensitivity_catalog.json")
    names = {
        "sanity_check",
        *(row["run_id"] for row in catalog if row["run_id"] != "baseline"),
    }
    assert set(visited) == set(rendered) == names
    assert len(visited) == len(rendered) == len(names)
    assert all(row["status"] == "complete" for row in catalog)
