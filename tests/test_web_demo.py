"""Demo isolation and admission policy, including direct HTTP requests."""

import io
import json
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from riskonomix import StudyResults
from riskonomix.catalog import default_settings
from riskonomix.web.app import create_app
from riskonomix.web.demo import COOKIE, Policy

HOST = "https://localhost"
HEADER = "X-Riskonomix-Workspace"


def open_session(client):
    result = client.post("/api/session", json={})
    assert result.status_code == 200, result.text
    assert "HttpOnly" in result.headers["set-cookie"]
    assert "Secure" in result.headers["set-cookie"]
    assert "samesite=strict" in result.headers["set-cookie"].lower()
    client.headers[HEADER] = result.json()["workspace"]
    return result.json()


@pytest.fixture
def visitors(tmp_path, monkeypatch):
    monkeypatch.setenv("RISKONOMIX_DEMO", "1")
    app = create_app(tmp_path)
    with TestClient(app, base_url=HOST) as first:
        second = TestClient(app, base_url=HOST)
        try:
            open_session(first)
            open_session(second)
            yield first, second, app.state
        finally:
            second.close()


def test_session_ownership_and_expiration(visitors):
    first, second, state = visitors
    sessions = state.sessions
    token = first.cookies[COOKIE]
    ws = sessions.active[token]
    other = sessions.active[second.cookies[COOKIE]]
    assert token not in str(ws.store.root)
    assert ws.store.root != other.store.root
    assert first.get("/api/catalog").headers["cache-control"] == "no-store"
    assert (
        first.put("/api/draft", json={"configuration": {"title": "mine"}}).status_code
        == 200
    )
    assert second.get("/api/draft").json()["configuration"] is None
    assert second.get("/api/storage").json()["host_path"] == ""
    assert first.get("/api/storage").json()["bytes"] > 0
    assert (
        second.get(
            "/api/input-tables/apc",
            params={"directory": str(ws.store.root / "runs")},
        ).status_code
        == 422
    )
    assert (
        first.delete(
            "/api/session", headers={"origin": "https://example.org"}
        ).status_code
        == 403
    )
    assert (
        first.get("/api/health", headers={"host": "unexpected.invalid"}).status_code
        == 400
    )
    stale = first.headers[HEADER]
    ws.touched -= 1801
    sessions.sweep()
    assert not ws.store.root.exists() and other.store.root.exists()
    assert first.get("/api/runs").status_code == 410
    assert open_session(first)["replaced"]
    assert first.headers[HEADER] != stale
    assert (
        first.put(
            "/api/draft", json={"configuration": {}}, headers={HEADER: stale}
        ).status_code
        == 410
    )
    assert first.get("/api/draft").json()["configuration"] is None
    assert first.delete("/api/session").status_code == 200
    assert COOKIE not in first.cookies
    assert second.get("/api/runs").status_code == 200
    assert list(sessions.active) == [second.cookies[COOKIE]]


def test_restart_and_local_mode(monkeypatch, tmp_path):
    marker = tmp_path / "runs" / "local.txt"
    marker.parent.mkdir()
    marker.write_text("keep")
    remnant = tmp_path / ".demo" / "session-abandoned"
    remnant.mkdir(parents=True)
    monkeypatch.setenv("RISKONOMIX_DEMO", "1")
    with TestClient(create_app(tmp_path), base_url=HOST) as client:
        assert not remnant.exists()
        assert client.get("/api/runs").status_code == 410
        assert client.get("/api/health").status_code == 200
        assert not client.cookies
        open_session(client)
        old = client.cookies[COOKIE]
    with TestClient(create_app(tmp_path), base_url=HOST) as client:
        client.headers["cookie"] = f"{COOKIE}={old}"
        assert client.get("/api/session").status_code == 410
        assert client.post("/api/session").json()["replaced"]
    assert marker.read_text() == "keep"
    monkeypatch.delenv("RISKONOMIX_DEMO")
    with TestClient(create_app(tmp_path)) as local:
        assert local.get("/api/catalog").json()["demo"] is None
        assert local.post("/api/session").json()["workspace"] is None
        assert not local.cookies
        assert local.delete("/api/session").status_code == 404
        assert local.get("/api/draft").status_code == 200
        assert marker.read_text() == "keep"


def test_local_and_demo_share_the_scenario_but_use_different_workloads():
    local = default_settings()
    demo = Policy().defaults
    workload = {
        "population": {"cohort_n", "replications", "calibration_n", "validation_n"},
        "clinical_calibration": {"reference_tumors"},
        "detection_calibration": {"reference_histories", "validation_histories"},
        "prediction": {"bootstrap_samples"},
        "execution": {"workers"},
    }
    assert local.model_dump(exclude=workload) == demo.model_dump(exclude=workload)
    assert local.population.replications * local.population.cohort_n == 10000
    assert demo.population.replications * demo.population.cohort_n == 2000


def test_demo_screening_comparison():
    settings = Policy().defaults
    assert settings.reference == "conventional"
    assert settings.strategy_model(settings.reference) is None
    assert settings.strategy_policy(settings.reference).conventional_interval_years == 2
    assert settings.population.cohort_n * settings.population.replications == 2000
    assert settings.analyses == ("valuation_psa",)
    assert (
        settings.models["model_a"].noise_identity
        != settings.models["model_b"].noise_identity
    )
    for strategy, auc, price, cutoffs in (
        ("model_a", 0.65, 25, (0.20, 0.50, 0.85)),
        ("model_b", 0.75, 150, (0.25, 0.50, 0.75)),
    ):
        model = settings.models[strategy]
        assert model.definition.generator == "gaussian_auc"
        assert model.definition.target == auc
        assert model.prediction_cost == price
        policy = settings.strategy_policy(strategy)
        assert policy.cutoff_mode == "percentile"
        assert policy.percentiles == cutoffs
        assert policy.intervals_years == (4, 3, 2, 1)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("execution.artifacts", "detailed"),
        ("execution.use_cache", True),
        ("execution.workers", 4),
        ("execution.cache_root", "/tmp"),
        ("presentation.title", "a" * 161),
        ("inputs.directory", "/data"),
        ("analyses", ["sensitivity"]),
        ("population.cohort_n", 1001),
        ("population.replications", 12),
        ("population.calibration_n", 2001),
        ("population.maximum_age", 1000000),
        ("detection_calibration.reference_histories", 100000),
        ("clinical_calibration.reference_tumors", 100000),
        ("prediction.bootstrap_samples", 100000),
        ("prediction.auc_defaults.solver_iterations", 10000),
        ("psa.ceac_points", 2002),
        ("psa.draws", 1001),
        ("presentation.figure_dpi", 5000),
        ("economics.willingness_to_pay", list(range(30))),
    ],
)
def test_limit_applies_before_worker_and_to_direct_calls(visitors, field, value):
    client, _, state = visitors
    settings = state.sessions.policy.defaults.model_dump(mode="json")
    parent = settings
    *groups, key = field.split(".")
    for group in groups:
        parent = parent[group]
    parent[key] = value
    body = {"configuration": settings}
    for path in ("validate", "preparation", "runs"):
        assert client.post("/api/" + path, json=body).status_code == 422
    assert client.put("/api/draft", json=body).status_code == 422
    assert client.get("/api/runs").json() == []
    assert not state.manager.processes


def test_upload_and_path_rejections(visitors):
    client, _, state = visitors
    for path in ("inputs?kind=roc", "input-tables", "storage/cleanup"):
        assert (
            client.post("/api/" + path, files={"file": ("x.csv", b"test")}).status_code
            == 403
        )
    assert client.get("/api/inputs").json() == []
    catalog = client.get("/api/catalog").json()
    assert set(catalog["model_templates"]) == {"auc", "cindex", "roc"}
    settings = catalog["defaults"]
    settings["models"][next(iter(settings["models"]))] = catalog["model_templates"][
        "roc"
    ]
    settings["method"] = "mixed"
    assert (
        client.post("/api/validate", json={"configuration": settings}).status_code
        == 200
    )
    catalog["model_templates"]["roc"]["definition"]["curve_path"] = str(
        state.manager.root / "private.csv"
    )
    assert client.post("/api/runs", json={"configuration": settings}).status_code == 422
    assert (
        client.put(
            "/api/draft",
            json={
                "configuration": {
                    "models": {"x": {"definition": {"scores_path": "/tmp/foo"}}}
                }
            },
        ).status_code
        == 422
    )
    assert client.post("/api/validate", content=b" " * 132000).status_code == 413
    assert (
        client.put(
            "/api/draft",
            content=iter([b" " * 70000, b" " * 70000]),
            headers={"content-type": "application/json"},
        ).status_code
        == 413
    )


@pytest.mark.parametrize("limit", [{"models": 1}, {"strategies": 2}])
def test_smaller_limits_adjust_only_the_demo_preset(tmp_path, monkeypatch, limit):
    monkeypatch.setenv("RISKONOMIX_DEMO", "1")
    monkeypatch.setenv(
        "RISKONOMIX_DEMO_LIMITS",
        json.dumps(
            dict(
                limit,
                evaluation=400,
                preparation=300,
                replications=1,
                draws=50,
                thresholds=3,
            )
        ),
    )
    with TestClient(create_app(tmp_path), base_url=HOST) as client:
        open_session(client)
        config = client.get("/api/catalog").json()["defaults"]
        assert config["strategies"] == ["conventional", "model_a"]
        assert set(config["models"]) == {"model_a"}
        assert {p["id"] for p in config["policies"]} == {"usual", "shared"}
        assert config["population"]["replications"] == 1
        assert config["population"]["cohort_n"] == 400
        assert config["population"]["calibration_n"] == 300
        assert config["psa"]["draws"] == 50
        assert len(config["economics"]["willingness_to_pay"]) == 3
        assert client.post("/api/validate", json={"configuration": config}).is_success
        config["population"]["cohort_n"] += 1
        assert (
            client.post("/api/runs", json={"configuration": config}).status_code == 422
        )
    monkeypatch.setenv("RISKONOMIX_DEMO_LIMITS", '{"typo":1}')
    with pytest.raises(ValueError, match="typo"):
        create_app(tmp_path)


@pytest.mark.parametrize(
    ("limit", "status"),
    [
        ("requests_per_minute", 429),
        ("ip_per_minute", 429),
        ("global_per_minute", 429),
        ("new_sessions_per_minute", 429),
        ("sessions", 503),
    ],
)
def test_configurable_rate_and_session_caps(tmp_path, monkeypatch, limit, status):
    monkeypatch.setenv("RISKONOMIX_DEMO", "1")
    monkeypatch.setenv("RISKONOMIX_ACA_INGRESS", "1")
    monkeypatch.setenv("RISKONOMIX_DEMO_LIMITS", json.dumps({limit: 1}))
    with TestClient(create_app(tmp_path), base_url=HOST) as client:
        client.headers["X-Forwarded-For"] = "10.10.10.1, 192.0.2.1"
        open_session(client)
        if limit != "requests_per_minute":
            client.cookies.clear()
        client.headers["X-Forwarded-For"] = "10.10.10.2, 192.0.2.1"
        response = client.post("/api/session", json={})
        assert response.status_code == status
        if status == 429:
            assert int(response.headers["retry-after"]) > 0
        assert client.get("/api/health").status_code == 200


def test_storage_and_run_caps(visitors):
    first, second, state = visitors
    store = state.sessions.active[first.cookies[COOKIE]].store
    config = state.sessions.policy.defaults.model_dump(mode="json")
    filler = store.root / "filler"
    with filler.open("wb") as fp:
        fp.truncate(64 * 1024**2)
    assert first.post("/api/runs", json={"configuration": config}).status_code == 422
    with filler.open("wb") as fp:
        fp.truncate(512 * 1024**2)
    assert second.post("/api/runs", json={"configuration": config}).status_code == 422
    filler.unlink()
    for index in range(6):
        store.create(str(index), config)
        store.finish(str(index), "failed")
    assert first.post("/api/runs", json={"configuration": config}).status_code == 422
    assert second.get("/api/runs").json() == []
    assert not state.manager.processes


def wait_idle(manager, timeout=90):
    deadline = time.monotonic() + timeout
    while manager.processes:
        assert time.monotonic() < deadline
        time.sleep(0.1)


@pytest.mark.integration
def test_concurrent_sessions_and_owner_termination(visitors):
    first, second, state = visitors
    config = state.sessions.policy.defaults.model_dump(mode="json")

    def start(client):
        return client.post("/api/runs", json={"configuration": config})

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(start, [first, second]))
    assert sorted(r.status_code for r in responses) == [201, 409]
    index = next(i for i, r in enumerate(responses) if r.status_code == 201)
    owner, other = (first, second) if index == 0 else (second, first)
    run_id = responses[index].json()["id"]
    assert other.get("/api/session").json()["busy"]
    assert run_id not in responses[1 - index].text
    assert other.get("/api/runs").json() == []
    base = "/api/runs/" + run_id
    for suffix in (
        "",
        "/results",
        "/configuration",
        "/compare?reference=conventional",
        "/download",
        "/download?kind=bundle",
    ):
        assert other.get(base + suffix).status_code == 404
    for suffix in ("/cancel", "/report", "/reanalyze"):
        assert other.post(base + suffix, json={"overrides": {}}).status_code == 404
    assert other.delete(base).status_code == 404
    assert other.delete("/api/session").status_code == 200
    assert state.manager.processes
    root = state.manager.owner.root
    assert owner.delete("/api/session").status_code == 200
    assert not state.manager.processes and not root.exists()


@pytest.mark.integration
@pytest.mark.parametrize("reason", ["runtime", "storage"])
def test_watchdog_reaps_worker_and_releases_slot(tmp_path, monkeypatch, reason):
    monkeypatch.setenv("RISKONOMIX_DEMO", "1")
    if reason == "runtime":
        monkeypatch.setenv("RISKONOMIX_DEMO_LIMITS", '{"runtime_seconds":1}')
    app = create_app(tmp_path)
    with TestClient(app, base_url=HOST) as client:
        open_session(client)
        config = client.get("/api/catalog").json()["defaults"]
        first = client.post("/api/runs", json={"configuration": config}).json()
        if reason == "storage":
            with (app.state.manager.owner.root / "oversize").open("wb") as f:
                f.truncate(65 * 1024**2)
        wait_idle(app.state.manager, 10)
        failed = client.get("/api/runs/" + first["id"]).json()
        assert failed["status"] == "failed" and reason in failed["error"]
        assert not client.get("/api/session").json()["busy"]
        if reason == "storage":
            (
                app.state.sessions.active[client.cookies[COOKIE]].store.root
                / "oversize"
            ).unlink()
        assert (
            client.post("/api/runs", json={"configuration": config}).status_code == 201
        )
        ws = app.state.sessions.active[client.cookies[COOKIE]]
        ws.touched -= 1900
        app.state.sessions.sweep()
        assert not ws.store.root.exists() and not app.state.manager.processes


@pytest.mark.integration
def test_demo_example_downloads_and_derived_jobs(visitors, tmp_path):
    client, other, state = visitors
    settings = client.get("/api/catalog").json()["defaults"]
    job = client.post("/api/runs", json={"configuration": settings}).json()
    base = "/api/runs/" + job["id"]
    wait_idle(state.manager)
    record = client.get(base).json()
    assert record["status"] == "completed" and record["has_report"], record["error"]
    assert other.get(base + "/download?kind=report").status_code == 404
    result = client.get(base + "/results").json()
    assert result["labels"] == {
        "conventional": "Standard of care",
        "model_a": "Model A",
        "model_b": "Model B",
    }
    ceac = result["tables"]["ceac"]
    assert {r["draws"] for r in ceac} == {500}
    for strategy, threshold in (
        ("model_a", 50000),
        ("conventional", 75000),
        ("model_b", 150000),
    ):
        curve = {
            r["wtp"]: r["probability_best"] for r in ceac if r["strategy"] == strategy
        }
        assert len(curve) == 2001
        assert curve[threshold] > 0.5
    reference = [r["probability_best"] for r in ceac if r["strategy"] == "conventional"]
    assert reference[0] < 0.5 and reference[-1] < 0.5
    assert not (
        state.sessions.active[client.cookies[COOKIE]].store.root / "scientific-cache"
    ).exists()
    for kind in ("report", "tables", "configuration", "bundle"):
        response = client.get(base + "/download", params={"kind": kind})
        assert response.status_code == 200 and response.content
        assert client.cookies[COOKIE].encode() not in response.content
    relocated = tmp_path / "download"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert not any("histories.parquet" in n for n in archive.namelist())
        archive.extractall(relocated)
    assert StudyResults.load(relocated).summary().height == 3
    assert "Standard of care" in (relocated / "report.html").read_text()
    assert (
        client.post(
            base + "/reanalyze", json={"overrides": {"psa.ceac_points": 100000}}
        ).status_code
        == 422
    )
    for path, body in (
        ("/reanalyze", {"overrides": {"economics.willingness_to_pay": [0, 80000]}}),
        ("/report", {}),
    ):
        derived = client.post(base + path, json=body)
        assert derived.status_code == 201, derived.text
        assert (
            other.post("/api/runs", json={"configuration": settings}).status_code == 409
        )
        wait_idle(state.manager)
        child = "/api/runs/" + derived.json()["id"]
        saved = client.get(child).json()
        assert saved["status"] == "completed", saved["error"]
        assert other.get(child + "/results").status_code == 404
        config = client.get(child + "/configuration").json()
        assert (
            client.post("/api/validate", json={"configuration": config}).status_code
            == 200
        )
    # Demo report generation works on a copy. Removing that original cannot
    # remove or corrupt the independent report.
    assert client.delete(base).is_success
    assert client.get(child + "/download?kind=report").is_success
