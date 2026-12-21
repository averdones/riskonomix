"""One managed process group across all workspaces, with no queue."""

from __future__ import annotations

import fcntl
import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from riskonomix.config import Settings
from riskonomix.preparation import run_steps
from riskonomix.web.demo import BUSY, MIB, Limits
from riskonomix.web.store import ACTIVE, Store, directory_bytes


class JobManager:
    def __init__(self, root: Path, limits: Limits | None):
        self.root = root
        self.limits = limits
        root.mkdir(parents=True, exist_ok=True)
        self.lock = (root / ".app.lock").open("a+")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self.lock.close()
            raise RuntimeError(
                "Another Riskonomix server is using this data folder"
            ) from exc
        self.processes: dict[str, subprocess.Popen] = {}
        self.owner: Store | None = None
        self.mutex = threading.RLock()

    def recover(self, store: Store):
        for run in store.list_runs():
            if run["status"] in ACTIVE:
                self.stop_progress(store, run["id"], "interrupted")
                store.update(
                    run["id"],
                    status="interrupted",
                    error="The application stopped before this run finished. Its settings and completed artifacts are retained.",
                )

    @staticmethod
    def stop_progress(store: Store, identifier: str, state: str) -> None:
        saved = store.get(identifier)["progress"]
        for step in saved.get("steps", []):
            if step["state"] == "running":
                step["state"] = state
        saved["label"] = state.capitalize()
        store.update(identifier, progress=saved)

    def check_worker(self):
        # A worker can briefly outlive its server. Never delete its workspace or
        # admit another job until the shared lock is free.
        with (self.root / ".worker.lock").open("a+") as probe:
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError(
                    "A previous worker is still stopping. Try again shortly."
                ) from exc

    def start(
        self,
        store: Store,
        config: dict,
        *,
        kind: str = "simulation",
        parent_id: str | None = None,
        overrides: dict | None = None,
    ) -> dict:
        with self.mutex:
            if self.processes:
                raise RuntimeError(
                    BUSY
                    if self.limits
                    else "Another job is running. Wait for it to finish or cancel it first."
                )
            self.check_worker()
            parent = store.get(parent_id) if parent_id else None
            if self.limits:
                if len(store.list_runs()) >= self.limits.runs:
                    raise ValueError(
                        "Demo run limit reached. Delete a run to make room."
                    )
                reserve = MIB
                if parent and parent["bundle"]:
                    reserve += directory_bytes(Path(parent["bundle"]))
                self.limits.check_storage(store, reserve=reserve)
            identifier = uuid.uuid4().hex
            steps = run_steps(Settings.model_validate(config), kind)
            store.create(identifier, config, kind, parent_id)
            root = store.root / "runs" / identifier
            try:
                store.update(identifier, progress={"steps": steps})
                root.mkdir()
                (root / "request.json").write_text(
                    json.dumps(
                        {
                            "config": config,
                            "kind": kind,
                            "copy_report": self.limits is not None and kind == "report",
                            "parent_id": parent_id,
                            "overrides": overrides or {},
                        },
                        indent=2,
                    )
                )
                with (root / "run.log").open("wb") as log:
                    process = subprocess.Popen(
                        [
                            sys.executable,
                            "-m",
                            "riskonomix.web.worker",
                            str(store.root),
                            identifier,
                            str(self.root),
                        ],
                        # Keep the application lock through subprocess startup,
                        # even if the server dies before the worker takes its lock.
                        pass_fds=(self.lock.fileno(),),
                        stdin=subprocess.DEVNULL,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        start_new_session=True,
                    )
                self.processes[identifier] = process
                self.owner = store
                store.update(identifier, pid=process.pid)
                threading.Thread(
                    target=self._watch, args=(store, identifier, process), daemon=True
                ).start()
            except Exception as exc:
                self.stop_workspace(store)
                store.finish(identifier, "failed", error=str(exc))
                raise
            return store.get(identifier)

    def _watch(self, store: Store, identifier: str, process: subprocess.Popen):
        failure = None
        if self.limits:
            deadline = time.monotonic() + self.limits.runtime_seconds
            while process.poll() is None:
                try:
                    if time.monotonic() >= deadline:
                        raise ValueError("This job reached the demo runtime limit.")
                    self.limits.check_storage(store)
                    process.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    continue
                except (ValueError, OSError) as error:
                    failure = str(error)
                    self.stop_group(process, grace=0)
                    break
        code = process.wait()
        with self.mutex:
            if self.processes.get(identifier) is not process:
                return
            try:
                current = store.get(identifier)
                if self.limits and not failure:
                    try:
                        self.limits.check_storage(store)
                    except ValueError as error:
                        failure = str(error)
                # Publish completion under the same lock that admits the next job.
                # A worker can still be exiting after it has saved its results.
                failure = failure or current["error"]
                if current["status"] == "cancelling":
                    status = "cancelled"
                elif code or failure or not current["bundle"]:
                    status = "failed"
                    failure = failure or (
                        f"Worker exited with status {code}; completed artifacts and settings were retained."
                    )
                else:
                    status = "completed"
                if status != "completed":
                    self.stop_progress(store, identifier, status)
                store.update(
                    identifier,
                    status=status,
                    error=failure,
                    bytes=directory_bytes(store.root / "runs" / identifier),
                )
            finally:
                self.processes.pop(identifier, None)
                self.owner = None

    @staticmethod
    def stop_group(process: subprocess.Popen, grace: float = 10):
        if process.poll() is not None:
            return
        try:
            process.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            except ProcessLookupError:
                pass

    def cancel(self, store: Store, identifier: str):
        with self.mutex:
            run = store.get(identifier)
            if run["status"] not in ACTIVE or self.owner is not store:
                raise RuntimeError("This run is no longer active")
            store.update(identifier, status="cancelling")
            (store.root / "runs" / identifier / "cancel").touch()
            process = self.processes.get(identifier)
            if process is not None:
                threading.Thread(
                    target=self.stop_group, args=(process,), daemon=True
                ).start()

    def stop_workspace(self, store: Store):
        with self.mutex:
            if self.owner is not store:
                return
            for identifier, process in self.processes.items():
                (store.root / "runs" / identifier / "cancel").touch()
                self.stop_group(process, grace=0 if self.limits else 10)
                self.stop_progress(store, identifier, "interrupted")
                store.finish(
                    identifier,
                    "interrupted",
                    error="Application stopped. Rerun the saved settings to start again.",
                    bytes=directory_bytes(store.root / "runs" / identifier),
                )
            self.processes.clear()
            self.owner = None

    def close(self):
        if self.owner:
            self.stop_workspace(self.owner)
        self.lock.close()
