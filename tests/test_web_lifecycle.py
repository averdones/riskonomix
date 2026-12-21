"""Real subprocess lifecycle and storage, independent of browser transport."""

import io
import time
import zipfile

import polars as pl
import pytest
from fastapi.testclient import TestClient

from riskonomix import Study, StudyResults
from riskonomix.catalog import default_settings
from riskonomix.economics import analyze_replications
from riskonomix.web.app import create_app
from riskonomix.web.store import Store

pytestmark = pytest.mark.integration


def wait_for(client, identifier, states, timeout=45):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        record = client.get(f"/api/runs/{identifier}").json()
        if record["status"] in states:
            return record
        time.sleep(0.1)
    pytest.fail(f"Worker did not reach {states}: {record}")


def small_config():
    return Study.from_config(
        default_settings(),
        overrides={
            "clinical_calibration.reference_tumors": 400,
            "detection_calibration.reference_histories": 1000,
            "detection_calibration.validation_histories": 1000,
            "population.calibration_n": 200,
            "population.validation_n": 200,
            "population.cohort_n": 10,
            "population.replications": 2,
            "prediction.bootstrap_samples": 5,
            "execution.workers": 1,
            "execution.chunk_size": 7,
            "psa.draws": 5,
        },
    ).settings.model_dump(mode="json")


def test_single_worker_cancel_and_shutdown_keep_settings(tmp_path):
    config = default_settings().model_dump(mode="json")
    app = create_app(tmp_path)
    with TestClient(app) as client:
        first = client.post("/api/runs", json={"configuration": config})
        assert first.status_code == 201, first.text
        identifier = first.json()["id"]
        assert (
            client.post("/api/runs", json={"configuration": config}).status_code == 409
        )
        assert client.delete(f"/api/runs/{identifier}").status_code == 409
        assert client.post("/api/storage/cleanup").status_code == 409
        assert client.post(f"/api/runs/{identifier}/cancel").status_code == 200
        assert wait_for(client, identifier, {"cancelled"})["config"] == config
        with app.state.manager.mutex:
            assert not app.state.manager.processes
        # Even a killed writer with an invalid partial bundle can rerun settings.
        partial = tmp_path / "runs" / identifier / "partial"
        partial.mkdir()
        app.state.store.update(identifier, bundle=str(partial))
        assert client.get(f"/api/runs/{identifier}/configuration").json() == config
        assert client.delete(f"/api/runs/{identifier}").status_code == 200
        second = client.post("/api/runs", json={"configuration": config}).json()
    with TestClient(create_app(tmp_path)) as client:
        saved = client.get(f"/api/runs/{second['id']}").json()
        assert saved["status"] == "interrupted"
        assert saved["config"] == config


def test_completed_run_download_reanalysis_reload_and_input_cleanup(tmp_path):
    config = small_config()
    app = create_app(tmp_path)
    with TestClient(app) as client:
        unused = client.post(
            "/api/inputs?kind=roc",
            files={"file": ("roc.csv", b"fpr,tpr\n0,0\n0.5,0.8\n1,1\n")},
        ).json()
        client.put("/api/draft", json={"configuration": {"source": unused["path"]}})
        assert client.post("/api/storage/cleanup").json()["freed_bytes"] == 0
        client.put("/api/draft", json={"configuration": config})
        assert client.post("/api/storage/cleanup").json()["freed_bytes"] > 0
        response = client.post("/api/runs", json={"configuration": config})
        assert response.status_code == 201, response.text
        identifier = response.json()["id"]
        # Hold the job slot after worker exit. A client seeing "completed"
        # must be able to start its next job immediately.
        with app.state.manager.mutex:
            worker = app.state.manager.processes[identifier]
            assert worker.wait(timeout=60) == 0
            assert app.state.store.get(identifier)["status"] == "running"
        record = wait_for(client, identifier, {"completed", "failed"}, timeout=60)
        assert record["status"] == "completed", record
        assert record["has_results"] and record["has_report"]
        steps = {step["id"]: step["state"] for step in record["progress"]["steps"]}
        assert steps["population_validation"] == "not_needed"
        assert steps["population_calibration"] == "completed"
        assert steps["finalization"] == "completed"
        assert set(steps.values()) <= {"completed", "reused", "not_needed"}
        result = client.get(f"/api/runs/{identifier}/results")
        assert result.status_code == 200, result.text
        assert len(result.json()["tables"]["ceac"]) == 2001 * 3
        saved = result.json()
        run_files = sorted((tmp_path / "runs" / identifier).rglob("*"))
        before = {path: path.read_bytes() for path in run_files if path.is_file()}
        same = client.get(
            f"/api/runs/{identifier}/compare",
            params={"reference": saved["reference"]},
        ).json()
        for name in ("incremental_outcomes", "nmb", "frontier", "replication_outcomes"):
            assert same["tables"][name] == saved["tables"][name]
        other = next(
            s for s in saved["settings"]["strategies"] if s != saved["reference"]
        )
        switched = client.get(
            f"/api/runs/{identifier}/compare", params={"reference": other}
        ).json()
        expected = analyze_replications(
            pl.DataFrame(saved["tables"]["replication_outcomes"]),
            pl.read_parquet(
                next((tmp_path / "runs" / identifier).rglob("economic_totals.parquet"))
            ),
            other,
            saved["settings"]["economics"]["willingness_to_pay"],
            saved["settings"]["economics"]["confidence_level"],
        )
        assert switched["reference"] == other
        assert {r["reference"] for r in switched["tables"]["nmb"]} == {other}
        assert switched["tables"]["nmb"] == expected["nmb"].to_dicts()
        assert {r["reference"] for r in switched["tables"]["replication_outcomes"]} == {
            other
        }

        def best(rows):
            top = {}
            for r in rows:
                if r["wtp"] not in top or r["nmb"] > top[r["wtp"]]["nmb"]:
                    top[r["wtp"]] = r
            return {wtp: r["strategy"] for wtp, r in top.items()}

        assert best(switched["tables"]["nmb"]) == best(saved["tables"]["nmb"])
        assert switched["tables"]["frontier"] == saved["tables"]["frontier"]
        assert (
            client.get(
                f"/api/runs/{identifier}/compare", params={"reference": "missing"}
            ).status_code
            == 422
        )
        assert {
            path: path.read_bytes() for path in run_files if path.is_file()
        } == before
        download = client.get(f"/api/runs/{identifier}/download?kind=bundle")
        destination = tmp_path / "relocated"
        with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
            archive.extractall(destination)
        assert StudyResults.load(destination).summary().height == 3
        rerun = Study.from_config(
            __import__("json").loads((destination / "riskonomix.json").read_text()),
            base_dir=destination,
        )
        rerun.validate()
        derived = client.post(
            f"/api/runs/{identifier}/reanalyze",
            json={
                "overrides": {
                    "economics.willingness_to_pay": [0, 75000],
                    "reference": next(iter(config["models"])),
                }
            },
        )
        assert derived.status_code == 201, derived.text
        outcome = wait_for(client, derived.json()["id"], {"completed", "failed"})
        assert outcome["status"] == "completed", outcome
        assert {step["state"] for step in outcome["progress"]["steps"]} == {"completed"}
        assert client.get(f"/api/runs/{outcome['id']}/results").json()["settings"][
            "economics"
        ]["willingness_to_pay"] == [0, 75000]
    with TestClient(create_app(tmp_path)) as client:
        assert len(client.get("/api/runs").json()) == 2
        assert client.delete(f"/api/runs/{identifier}").status_code == 200
        assert client.get(f"/api/runs/{outcome['id']}/results").status_code == 200
        invalid = client.post(
            f"/api/runs/{outcome['id']}/reanalyze",
            json={"overrides": {"reference": "missing"}},
        )
        assert invalid.status_code == 201
        failed = wait_for(client, invalid.json()["id"], {"failed"})
        assert "selected reference" in failed["error"]
        assert failed["bytes"] > 0
        assert client.get(f"/api/runs/{outcome['id']}/results").status_code == 200


def test_server_lock_rejects_a_second_server(tmp_path):
    Store(tmp_path)
    with TestClient(create_app(tmp_path)):
        with pytest.raises(RuntimeError, match="Another Riskonomix server"):
            with TestClient(create_app(tmp_path)):
                pass


@pytest.mark.parametrize("obsolete", [1, 999])
def test_other_database_formats_are_archived_unchanged_and_the_app_starts(
    tmp_path, obsolete
):
    store = Store(tmp_path)
    with store.connect() as db:
        db.execute(f"PRAGMA user_version={obsolete}")
    (tmp_path / "runs" / "old-run").mkdir()
    (tmp_path / "runs" / "old-run" / "result.txt").write_text("kept")
    (tmp_path / "scientific-cache").mkdir()
    before = store.path.read_bytes()
    with TestClient(create_app(tmp_path)) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/runs").json() == []
    (archive,) = (tmp_path / "previous-versions").iterdir()
    assert archive.name.endswith(f"-database-format-{obsolete}")
    assert (archive / "app.sqlite3").read_bytes() == before
    assert (archive / "runs" / "old-run" / "result.txt").read_text() == "kept"
    assert (archive / "scientific-cache").is_dir()
    assert not (tmp_path / "scientific-cache").exists()
    assert sorted(p.name for p in (tmp_path / "runs").iterdir()) == []
    # A restart keeps the new data and does not archive again.
    Store(tmp_path)
    assert len(list((tmp_path / "previous-versions").iterdir())) == 1
