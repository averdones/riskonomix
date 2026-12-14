"""Public model/policy, compact storage and local browser contracts."""

from pathlib import Path

import polars as pl
import pytest
from fastapi.testclient import TestClient
from polars.testing import assert_frame_equal

from riskonomix import Study, StudyResults, progress
from riskonomix.catalog import default_settings
from riskonomix.inspection import inspect_bundle
from riskonomix.persistence import DETAILED_TABLES
from riskonomix.web.app import create_app, host_data_path


@pytest.fixture(scope="module")
def paired_study(tmp_path_factory):
    root = tmp_path_factory.mktemp("policies")
    raw = default_settings().model_dump(mode="json")
    model_id = next(iter(raw["models"]))
    screening = raw["screening"]
    raw.update(
        models={model_id: raw["models"][model_id]},
        policies=[
            {"id": "shared", "label": "Shared", "screening": screening},
            {
                "id": "annual",
                "label": "Annual",
                "screening": {**screening, "intervals_years": [1, 1, 1]},
            },
            {
                "id": "usual",
                "label": "Usual",
                "screening": {**screening, "start_age": 55, "stop_age": 70},
            },
        ],
        strategy_specs=[
            {
                "id": "risk_based",
                "label": "Risk based",
                "model_id": model_id,
                "policy_id": "shared",
            },
            {
                "id": "annual",
                "label": "Annual",
                "model_id": model_id,
                "policy_id": "annual",
            },
            {
                "id": "usual",
                "label": "Usual screening",
                "model_id": None,
                "policy_id": "usual",
            },
        ],
        strategies=["risk_based", "annual", "usual"],
        reference="usual",
    )
    study = Study.from_config(
        raw,
        overrides={
            "clinical_calibration.reference_tumors": 400,
            "detection_calibration.reference_histories": 1000,
            "detection_calibration.validation_histories": 1000,
            "population.calibration_n": 300,
            "population.validation_n": 300,
            "population.cohort_n": 12,
            "population.replications": 2,
            "prediction.bootstrap_samples": 8,
            "execution.workers": 1,
            "execution.chunk_size": 7,
            "execution.output_root": str(root / "detailed"),
            "execution.use_cache": False,
            "execution.progress": False,
            "execution.artifacts": "detailed",
            "psa.draws": 7,
            "presentation.render": False,
        },
    )
    prepared = study.prepare()
    detailed = prepared.run()
    standard = prepared.run(
        overrides={
            "execution.artifacts": "standard",
            "execution.output_root": str(root / "standard"),
        }
    )
    return prepared, detailed, standard


def test_browser_population_and_analyses_are_explicit():
    settings = default_settings()
    assert settings.population.cohort_n * settings.population.replications == 10_000
    assert settings.population.calibration_n == settings.population.validation_n == 2000
    assert settings.analyses == ("valuation_psa",)
    assert settings.execution.artifacts == "standard"
    assert settings.execution.use_cache is False


@pytest.mark.integration
def test_model_policies_share_scores_without_duplicate_construction(paired_study):
    prepared, detailed, _ = paired_study
    assert len(prepared.models) == 1
    rows = detailed.table("clinical_outcomes")
    left = rows.filter(pl.col("strategy") == "risk_based").sort("woman_id")
    right = rows.filter(pl.col("strategy") == "annual").sort("woman_id")
    assert left["score"].equals(right["score"])
    assert right["interval_years"].eq(1).all()
    conventional = detailed.table("valued_events").filter(
        (pl.col("strategy") == "usual") & (pl.col("resource") == "prediction")
    )
    assert conventional.is_empty()
    assert inspect_bundle(detailed.output_dir)["checks"] == "passed"


@pytest.mark.integration
def test_policy_branch_is_identical_when_run_alone(paired_study, tmp_path):
    prepared, combined, _ = paired_study
    raw = prepared.settings.model_dump(mode="json")
    raw.update(
        strategies=["annual"],
        reference="annual",
        strategy_specs=[
            spec for spec in raw["strategy_specs"] if spec["id"] == "annual"
        ],
        analyses=[],
    )
    raw["execution"].update(output_root=str(tmp_path), workers=2, chunk_size=5)
    # Reprepare through the public API; native predictions keep their identities.
    alone = Study.from_config(raw).prepare(reuse=prepared).run()
    for name in (
        "clinical_outcomes",
        "resource_events",
        "health_intervals",
        "patient_outcomes",
    ):
        expected = combined.table(name).filter(pl.col("strategy") == "annual")
        actual = alone.table(name)
        # Canonical sorting handles chunk/worker layout without relaxing values.
        columns = [
            c
            for c in (
                "replication",
                "woman_id",
                "time",
                "boundary_order",
                "start",
                "end",
                "resource",
            )
            if c in actual.columns
        ]
        assert_frame_equal(
            actual.sort(columns), expected.sort(columns), check_exact=True
        )


@pytest.mark.integration
def test_compact_numerics_match_detailed_and_are_independently_reloadable(
    paired_study, monkeypatch
):
    _, detailed, standard = paired_study
    for name in (
        "summary",
        "economic_totals",
        "replication_outcomes",
        "incremental_outcomes",
        "nmb",
        "frontier",
        "clinical_summary",
        "psa_draws",
        "psa_strategy_outcomes",
        "psa_components",
        "ceac",
    ):
        left, right = detailed.table(name), standard.table(name)
        keys = [
            k for k in ("strategy", "replication", "draw", "wtp") if k in left.columns
        ]
        assert_frame_equal(
            left.sort(keys),
            right.sort(keys),
            check_exact=False,
            rel_tol=1e-12,
            abs_tol=1e-10,
        )
    assert not any(
        (standard.output_dir / "tables" / f"{name}.parquet").exists()
        for name in DETAILED_TABLES
    )
    assert inspect_bundle(standard.output_dir)["checks"] == "passed"
    monkeypatch.setattr(
        Study, "run", lambda *a, **k: pytest.fail("Simulation during report/reanalysis")
    )
    assert StudyResults.load(standard.output_dir).render_report().is_file()
    derived = standard.reanalyze(
        {"reference": "annual", "economics.willingness_to_pay": [0, 75000, 150000]}
    )
    assert set(derived.table("nmb")["reference"]) == {"annual"}
    assert 75000.0 in derived.table("ceac")["wtp"]
    assert inspect_bundle(derived.output_dir)["checks"] == "passed"


def test_structured_progress_is_independent_of_terminal_and_cancellation_is_cleanup_safe():
    events = []
    with progress.observe(events.append), progress.session(False):
        progress.stage("Work")
        list(progress.track(range(3), "Women", 3, "women"))
    assert any(e.total == 3 and e.completed == 3 for e in events)
    with progress.observe(events.append, cancelled=lambda: True):
        with pytest.raises(progress.SimulationCancelled):
            progress.checkpoint()
        progress.checkpoint()  # Failure preservation must still be able to write metadata.


def test_web_catalog_drafts_inputs_and_path_boundaries(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        response = client.get("/api/catalog")
        assert response.status_code == 200
        config = response.json()["defaults"]
        assert config["population"]["cohort_n"] == 1000
        assert (
            client.post("/api/validate", json={"configuration": config}).status_code
            == 200
        )
        assert (
            client.put("/api/draft", json={"configuration": config}).status_code == 200
        )
        assert client.get("/api/draft").json()["configuration"] == config
        invalid = client.post(
            "/api/inputs?kind=roc",
            files={"file": ("curve.csv", b"specificity,tpr\n0,0\n1,1\n")},
        )
        assert invalid.status_code == 422
        valid = client.post(
            "/api/inputs?kind=roc",
            files={"file": ("curve.csv", b"fpr,tpr\n0,0\n0.2,0.6\n1,1\n")},
        )
        assert valid.status_code == 201
        assert Path(valid.json()["path"]).is_relative_to(tmp_path)
        config["inputs"]["directory"] = "/etc"
        assert (
            client.post("/api/validate", json={"configuration": config}).status_code
            == 422
        )
        assert (
            client.put(
                "/api/draft",
                json={"configuration": {}},
                headers={"origin": "https://example.org"},
            ).status_code
            == 403
        )
    with TestClient(create_app(tmp_path)) as client:
        assert client.get("/api/draft").json()["configuration"]
        assert (tmp_path / "app.sqlite3").is_file()


@pytest.mark.parametrize(
    ("configured", "workdir", "home", "expected"),
    [
        (None, None, None, ("/data", True)),
        (
            "./riskonomix-data",
            "/Users/me/riskonomix",
            None,
            ("/Users/me/riskonomix/riskonomix-data", True),
        ),
        ("../shared/data/", "/home/me/repo", None, ("/home/me/shared/data", True)),
        ("/srv/riskonomix", "/home/me/repo", None, ("/srv/riskonomix", True)),
        ("~/riskonomix-data", None, "/home/me", ("/home/me/riskonomix-data", True)),
        ("~/riskonomix-data", None, None, ("~/riskonomix-data", False)),
        ("D:\\data", None, None, ("D:\\data", True)),
        (".\\data", "C:\\Users\\me\\repo", None, ("C:\\Users\\me\\repo\\data", True)),
        ("./riskonomix-data", None, None, ("./riskonomix-data", False)),
    ],
)
def test_storage_reports_absolute_host_folder(configured, workdir, home, expected):
    assert host_data_path(configured, workdir, home, "/data") == expected


def test_storage_endpoint_resolves_compose_relative_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("RISKONOMIX_HOST_DATA_DIR", "./riskonomix-data")
    monkeypatch.setenv("RISKONOMIX_HOST_WORKDIR", "/Users/me/riskonomix")
    monkeypatch.delenv("RISKONOMIX_HOST_HOME", raising=False)
    with TestClient(create_app(tmp_path)) as client:
        storage = client.get("/api/storage").json()
    assert storage["host_path"] == "/Users/me/riskonomix/riskonomix-data"
    assert storage["host_path_resolved"] is True
    assert storage["container_path"] == str(tmp_path.resolve())


@pytest.mark.parametrize("frontend_built", [False, True], ids=["unbuilt", "built"])
def test_http_contract_matches_generated_types_source(
    tmp_path, monkeypatch, frontend_built
):
    import json

    package = tmp_path / "package"
    if frontend_built:
        static = package / "static"
        static.mkdir(parents=True)
        (static / "index.html").write_text("<h1>Riskonomix</h1>")
    monkeypatch.setattr("riskonomix.web.app.__file__", str(package / "app.py"))
    app = create_app(tmp_path / "data")
    expected = json.loads((Path(__file__).parents[1] / "web/openapi.json").read_text())
    assert "/" not in app.openapi()["paths"]
    assert app.openapi() == expected
    with TestClient(app) as client:
        response = client.get("/")
        if frontend_built:
            assert response.status_code == 200
            assert response.text == "<h1>Riskonomix</h1>"
        else:
            assert response.status_code == 503
            assert "Frontend assets have not been built" in response.json()["detail"]


@pytest.mark.integration
def test_compact_sensitivity_retains_usable_child_results(paired_study, tmp_path):
    prepared, _, _ = paired_study
    result = prepared.run(
        overrides={
            "execution.artifacts": "standard",
            "execution.output_root": str(tmp_path),
            "analyses": ["valuation_psa", "sensitivity"],
            "sensitivity.areas": ["quality_of_life"],
            "sensitivity.quality_of_life_tests": ["screening"],
            "sensitivity.procedure_loss_factors": [0.5, 1.0],
        }
    )
    assert result.statuses()["sensitivity"]["status"] == "complete"
    assert result.table("sensitivity").height > 0
    assert result.table("sensitivity_nmb").height > 0
    children = list((result.output_dir / "sensitivity").glob("*/metadata/config.json"))
    assert children
    for config in children:
        child = StudyResults.load(config.parents[1])
        assert inspect_bundle(child.output_dir)["checks"] == "passed"
        assert not (child.output_dir / "tables/health_intervals.parquet").exists()
