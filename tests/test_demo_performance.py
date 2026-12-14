"""Opt-in local Docker measurement. Use a fresh cgroup per workload."""

import copy
import os
import subprocess
import time

import httpx
import pytest

from riskonomix.web.demo import COOKIE

pytestmark = [
    pytest.mark.performance,
    pytest.mark.skipif(
        not os.environ.get("RISKONOMIX_DEMO_BENCH_IMAGE"),
        reason="Set RISKONOMIX_DEMO_BENCH_IMAGE to an already-built linux/amd64 image",
    ),
]


def docker(*args: str) -> str:
    return subprocess.check_output(["docker", *args], text=True).strip()


@pytest.mark.parametrize("workload", ["default", "upper"])
def test_demo_container(workload):
    image = os.environ["RISKONOMIX_DEMO_BENCH_IMAGE"]
    assert (
        docker("image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", image)
        == "linux/amd64"
    )
    container = docker(
        "run",
        "--rm",
        "--detach",
        "--pull=never",
        "--platform=linux/amd64",
        "--cpus=2",
        "--memory=4g",
        "-p",
        "127.0.0.1::8000",
        "-e",
        "RISKONOMIX_DEMO=1",
        "-e",
        "RISKONOMIX_ALLOWED_HOSTS=demo.example.org",
        "-e",
        "RISKONOMIX_ACA_INGRESS=1",
        "-e",
        "OPENBLAS_NUM_THREADS=1",
        "-e",
        "POLARS_MAX_THREADS=2",
        image,
    )
    try:
        address = docker("port", container, "8000/tcp")
        with httpx.Client(
            base_url=f"http://{address}/api/",
            headers={"Host": "demo.example.org"},
            timeout=15,
        ) as client:
            deadline = time.monotonic() + 90
            while True:
                try:
                    if client.get("health").status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                if time.monotonic() > deadline:
                    pytest.fail(docker("logs", container))
                time.sleep(1)
            # Emulate the TLS-terminating ingress over the local loopback port.
            response = client.post("session", json={}).raise_for_status()
            client.headers.update(
                {
                    "Cookie": f"{COOKIE}={response.cookies[COOKIE]}",
                    "X-Riskonomix-Workspace": response.json()["workspace"],
                }
            )
            catalog = client.get("catalog").raise_for_status().json()
            settings = catalog["defaults"]
            limits = catalog["demo"]
            if workload == "upper":
                settings["population"].update(
                    cohort_n=limits["evaluation"] // limits["replications"],
                    replications=limits["replications"],
                    calibration_n=limits["preparation"],
                    validation_n=limits["preparation"],
                )
                settings["prediction"]["bootstrap_samples"] = limits["bootstrap"]
                settings["psa"]["draws"] = limits["draws"]
                # Retain the original stress workload of one AUC model, two
                # fitted C-index models and annual age-based screening.
                settings["policies"] = []
                settings["strategy_specs"] = []
                settings["models"] = {"model_a": settings["models"]["model_a"]}
                settings["strategies"] = ["model_a", "conventional"]
                settings["method"] = "mixed"
                for index in range(limits["models"] - 1):
                    key = f"cindex_{index}"
                    spec = copy.deepcopy(catalog["model_templates"]["cindex"])
                    spec["noise_identity"] = key
                    settings["models"][key] = spec
                    settings["strategies"].append(key)
                assert len(settings["strategies"]) == limits["strategies"]
                settings["screening"].update(
                    intervals_years=[1, 1, 1], conventional_interval_years=1
                )
            start = time.monotonic()
            response = client.post("runs", json={"configuration": settings})
            assert response.status_code == 201, response.text
            url = "runs/" + response.json()["id"]
            peak_disk = 0
            while True:
                job = client.get(url).raise_for_status().json()
                peak_disk = max(
                    peak_disk, client.get("storage").raise_for_status().json()["bytes"]
                )
                if job["status"] not in ("running", "cancelling"):
                    break
                assert time.monotonic() - start < limits["runtime_seconds"] + 30
                time.sleep(2)
            elapsed = time.monotonic() - start
            assert job["status"] == "completed" and job["has_report"], job["error"]
            curves = (
                client.get(url + "/results").raise_for_status().json()["tables"]["ceac"]
            )
            if workload == "default":
                assert len(curves) == 3 * 2001
                for threshold, leader in (
                    (50000, "model_a"),
                    (75000, "conventional"),
                    (150000, "model_b"),
                ):
                    assert any(
                        r["strategy"] == leader
                        and r["wtp"] == threshold
                        and r["probability_best"] > 0.5
                        for r in curves
                    )
            download = client.get(url + "/download?kind=bundle").raise_for_status()
            peak = int(docker("exec", container, "cat", "/sys/fs/cgroup/memory.peak"))
            print(
                f"{workload}: {elapsed:.1f}s, cgroup peak {peak / 2**20:.1f} MiB, sampled disk peak {peak_disk / 2**20:.2f} MiB, ZIP {len(download.content)} bytes"
            )
            assert elapsed < limits["runtime_seconds"] and peak < 4 * 2**30
            assert peak_disk < limits["session_mib"] * 2**20
            client.delete("session").raise_for_status()
    finally:
        docker("stop", container)
