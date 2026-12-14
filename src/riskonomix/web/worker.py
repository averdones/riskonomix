"""Subprocess adapter: all scientific work goes through the public Python API."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import sys
import time
from pathlib import Path

from riskonomix import StageError, Study, StudyResults, progress
from riskonomix.web.store import Store, directory_bytes


def execute(root: Path, identifier: str, manager_root: Path) -> None:
    store = Store(root)
    run_dir = root / "runs" / identifier
    request = json.loads((run_dir / "request.json").read_text())
    parent_pid = os.getppid()
    last = 0.0
    bundle = None
    saved_progress = store.get(identifier)["progress"]

    def cancelled():
        return (run_dir / "cancel").exists() or os.getppid() != parent_pid

    def observe(event):
        nonlocal last, bundle
        if event.kind == "bundle" and bundle is None:
            bundle = event.label
            store.update(identifier, bundle=bundle)
        timestamp = time.monotonic()
        step = next(
            (
                row
                for row in saved_progress.get("steps", [])
                if row["id"] == event.step_id
            ),
            None,
        )
        if step is not None:
            if event.kind == "step":
                step["state"] = event.state
            elif event.kind in {"task", "progress"}:
                step.update(
                    completed=event.completed,
                    total=event.total,
                    unit=event.unit,
                    detail=event.label,
                )
        if event.label and event.kind != "bundle":
            saved_progress.update(
                label=event.label,
                completed=event.completed,
                total=event.total,
                unit=event.unit,
            )
        if event.kind in {"step", "stage", "warning"} or timestamp - last >= 0.3:
            store.update(identifier, progress=saved_progress)
            last = timestamp

    with (manager_root / ".worker.lock").open("a+") as lock:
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
                    progress.start_step(
                        "reanalysis"
                        if request["kind"] == "reanalysis"
                        else "presentation"
                    )
                    parent = store.get(request["parent_id"])
                    source_path = Path(parent["bundle"])
                    # A timeout must never interrupt a write to a previous demo result.
                    if request["copy_report"]:
                        source_path = shutil.copytree(
                            source_path, run_dir / "results" / source_path.name
                        )
                    source = StudyResults.load(source_path)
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
                progress.finish_step()
                store.finish(
                    identifier,
                    "failed" if numerical_failures else "completed",
                    bundle=str(result.output_dir),
                    error="; ".join(numerical_failures) or None,
                    progress={**saved_progress, "label": "Complete"},
                )
        except Exception as exc:
            for row in saved_progress.get("steps", []):
                if row["state"] == "running":
                    row["state"] = "cancelled" if cancelled() else "failed"
            store.update(identifier, progress=saved_progress)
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
    execute(Path(sys.argv[1]).resolve(), sys.argv[2], Path(sys.argv[3]).resolve())
