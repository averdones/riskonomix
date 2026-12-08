"""Subprocess adapter: all scientific work goes through the public Python API."""

from __future__ import annotations

import fcntl
import json
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path

from riskonomix import StageError, Study, StudyResults, progress
from riskonomix.web.store import Store, directory_bytes


def execute(root: Path, identifier: str) -> None:
    store = Store(root)
    run_dir = root / "runs" / identifier
    request = json.loads((run_dir / "request.json").read_text())
    parent_pid = os.getppid()
    last = 0.0
    bundle = None

    def cancelled():
        return (run_dir / "cancel").exists() or os.getppid() != parent_pid

    def observe(event):
        nonlocal last, bundle
        if event.kind == "bundle" and bundle is None:
            bundle = event.label
            store.update(identifier, bundle=bundle)
        timestamp = time.monotonic()
        if event.kind in {"stage", "warning"} or timestamp - last >= 0.3:
            store.update(identifier, progress=asdict(event))
            last = timestamp

    with (root / ".worker.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with (
                progress.observe(observe, cancelled=cancelled),
                progress.session(False),
            ):
                if request["kind"] == "simulation":
                    config = request["config"]
                    config["execution"]["output_root"] = str(run_dir / "results")
                    config["execution"]["cache_root"] = str(root / "scientific-cache")
                    config["execution"]["progress"] = False
                    result = Study.from_config(config).run()
                else:
                    parent = store.get(request["parent_id"])
                    source = StudyResults.load(parent["bundle"])
                    if request["kind"] == "reanalysis":
                        result = source.reanalyze(
                            request["overrides"], output_root=run_dir / "results"
                        )
                    else:
                        result = source
                        if result.render_report() is None:
                            raise ValueError(
                                "Report regeneration failed; see retained stage diagnostics"
                            )
                statuses = result.statuses()
                numerical_failures = [
                    f"{s}: {v['reason']}"
                    for s, v in statuses.items()
                    if v["status"] == "failed" and s != "presentation"
                ]
                store.finish(
                    identifier,
                    "failed" if numerical_failures else "completed",
                    bundle=str(result.output_dir),
                    error="; ".join(numerical_failures) or None,
                    progress={
                        "kind": "stage",
                        "label": "Simulation complete; report unavailable"
                        if statuses.get("presentation", {}).get("status") == "failed"
                        else "Complete",
                    },
                )
        except Exception as exc:
            if isinstance(exc, StageError):
                bundle = str(exc.output_dir)
            store.finish(
                identifier,
                "cancelled" if cancelled() else "failed",
                error=str(exc),
                bundle=bundle,
            )
        finally:
            store.update(identifier, bytes=directory_bytes(run_dir))


if __name__ == "__main__":
    execute(Path(sys.argv[1]).resolve(), sys.argv[2])
