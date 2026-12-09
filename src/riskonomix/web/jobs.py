"""One managed process group, with no queue and no scientific calculations."""

from __future__ import annotations

import fcntl
import os
import signal
import subprocess
import sys
import threading
import uuid

from riskonomix.web.store import ACTIVE, Store, directory_bytes


class JobManager:
    def __init__(self, store: Store):
        self.store = store
        self.lock = (store.root / ".app.lock").open("a+")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self.lock.close()
            raise RuntimeError(
                "Another Riskonomix server is using this data folder"
            ) from exc
        self.processes: dict[str, subprocess.Popen] = {}
        self.mutex = threading.RLock()
        for run in store.list_runs():
            if run["status"] in ACTIVE:
                self.stop_progress(run["id"], "interrupted")
                store.update(
                    run["id"],
                    status="interrupted",
                    error="The application stopped before this run finished. Its settings and completed artifacts are retained.",
                )

    def stop_progress(self, identifier: str, state: str) -> None:
        saved = self.store.get(identifier)["progress"]
        for step in saved.get("steps", []):
            if step["state"] == "running":
                step["state"] = state
        saved["label"] = state.capitalize()
        self.store.update(identifier, progress=saved)

    def start(
        self,
        config: dict,
        *,
        kind: str = "simulation",
        parent_id: str | None = None,
        overrides: dict | None = None,
    ) -> dict:
        with self.mutex:
            # An orphan from a crashed development server must stop before a new job.
            with (self.store.root / ".worker.lock").open("a+") as probe:
                try:
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise RuntimeError(
                        "A previous worker is still stopping. Try again shortly."
                    ) from exc
            identifier = uuid.uuid4().hex
            self.store.create(identifier, config, kind, parent_id)
            from riskonomix.config import Settings
            from riskonomix.preparation import run_steps

            self.store.update(
                identifier,
                progress={"steps": run_steps(Settings.model_validate(config), kind)},
            )
            root = self.store.root / "runs" / identifier
            root.mkdir()
            import json

            (root / "request.json").write_text(
                json.dumps(
                    {
                        "config": config,
                        "kind": kind,
                        "parent_id": parent_id,
                        "overrides": overrides or {},
                    },
                    indent=2,
                )
            )
            try:
                with (root / "run.log").open("wb") as log:
                    process = subprocess.Popen(
                        [
                            sys.executable,
                            "-m",
                            "riskonomix.web.worker",
                            str(self.store.root),
                            identifier,
                        ],
                        stdin=subprocess.DEVNULL,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        start_new_session=True,
                    )
                self.processes[identifier] = process
                self.store.update(identifier, pid=process.pid)
                threading.Thread(
                    target=self._watch, args=(identifier, process), daemon=True
                ).start()
            except Exception as exc:
                self.store.finish(identifier, "failed", error=str(exc))
                raise
            return self.store.get(identifier)

    def _watch(self, identifier: str, process: subprocess.Popen):
        code = process.wait()
        with self.mutex:
            try:
                current = self.store.get(identifier)
            except KeyError:
                self.processes.pop(identifier, None)
                return
            if current["status"] in ACTIVE:
                self.stop_progress(
                    identifier,
                    "cancelled" if current["status"] == "cancelling" else "failed",
                )
                self.store.finish(
                    identifier,
                    "cancelled" if current["status"] == "cancelling" else "failed",
                    error=f"Worker exited with status {code}; completed artifacts and settings were retained.",
                )
            self.store.update(
                identifier, bytes=directory_bytes(self.store.root / "runs" / identifier)
            )
            self.processes.pop(identifier, None)

    @staticmethod
    def stop_group(process: subprocess.Popen):
        if process.poll() is not None:
            return
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            except ProcessLookupError:
                pass

    def cancel(self, identifier: str):
        with self.mutex:
            run = self.store.get(identifier)
            if run["status"] not in ACTIVE:
                raise RuntimeError("This run is no longer active")
            self.store.update(identifier, status="cancelling")
            (self.store.root / "runs" / identifier / "cancel").touch()
            process = self.processes.get(identifier)
            if process is not None:
                threading.Thread(
                    target=self.stop_group, args=(process,), daemon=True
                ).start()

    def close(self):
        with self.mutex:
            processes = list(self.processes.items())
            for identifier, _ in processes:
                self.stop_progress(identifier, "interrupted")
                self.store.finish(
                    identifier,
                    "interrupted",
                    error="Application stopped. Rerun the saved settings to start again.",
                )
                (self.store.root / "runs" / identifier / "cancel").touch()
        for _, process in processes:
            self.stop_group(process)
        fcntl.flock(self.lock, fcntl.LOCK_UN)
        self.lock.close()
