"""Serialize publication and replace only a verified experiment result.

Work and rollback directories share the destination filesystem. A small journal
allows the next writer to finish cleanup or restore the previous successful run.
"""

from __future__ import annotations

import os
import shutil
from contextlib import contextmanager
from pathlib import Path

from riskonomix.config import Settings
from riskonomix.persistence import (
    read_json,
    verify_artifacts,
    verify_bundle,
    write_json,
)


def _run_id(root: Path) -> str:
    return read_json(root / "metadata/provenance.json")["run_id"]


def _managed(root: Path, study: str) -> None:
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"Refusing to replace an unrelated destination: {root}")
    verify_artifacts(root)
    if read_json(root / "metadata/provenance.json")["study"] != study:
        raise ValueError(f"Destination belongs to another experiment: {root}")


def _recover(output: Path, study: str) -> None:
    work = output / ".work" / study
    journal = work / "publication.json"
    if not journal.exists():
        return
    record = read_json(journal)
    current, previous = output / study, work / "previous"
    if previous.exists():
        _managed(previous, study)
        if not current.exists():
            previous.rename(current)
        elif _run_id(current) == record["run_id"]:
            _managed(current, study)
            shutil.rmtree(previous)
        else:
            raise ValueError(
                f"Ambiguous interrupted publication; retained files in {work}"
            )
    if current.exists():
        _managed(current, study)
    journal.unlink()


@contextmanager
def experiment_lock(settings: Settings):
    """Reject concurrent writers promptly; OS locks release on process exit."""
    output = Path(settings.execution.output_root).resolve()
    work = output / ".work" / settings.study_name
    work.mkdir(parents=True, exist_ok=True)
    with (work / "writer.lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.write(b"\0")
            handle.flush()
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise ValueError(
                    f"Experiment {settings.study_name!r} already has an active writer"
                ) from exc
        else:
            import fcntl

            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError(
                    f"Experiment {settings.study_name!r} already has an active writer"
                ) from exc
        try:
            _recover(output, settings.study_name)
            destination = output / settings.study_name
            if destination.exists() or destination.is_symlink():
                _managed(destination, settings.study_name)
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def publish_bundle(root: Path, settings: Settings) -> Path:
    """Publish completed requested stages; partial/failed runs stay in work."""
    statuses = read_json(root / "metadata/stage_statuses.json")
    required = (
        "inputs",
        "clinical_calibration",
        "detection_calibration",
        "histories",
        "models",
        "predictions",
        "clinical",
        "valuation",
        "diagnostics",
        *(
            ("analysis",)
            if statuses.get("analysis", {}).get("status") != "not_requested"
            else ()
        ),
        *settings.analyses,
        *(("presentation",) if settings.presentation.render else ()),
    )
    if any(s["status"] == "failed" for s in statuses.values()) or any(
        statuses.get(stage, {}).get("status") != "complete" for stage in required
    ):
        return root
    verify_bundle(root)
    output = Path(settings.execution.output_root).resolve()
    work = output / ".work" / settings.study_name
    if root.parent != work:
        raise ValueError("Publication source must be this experiment's staged bundle")
    current, previous = output / settings.study_name, work / "previous"
    if current.exists() or current.is_symlink():
        _managed(current, settings.study_name)
    if previous.exists():
        raise ValueError("Unrecovered previous result; refusing publication")
    write_json(work / "publication.json", {"run_id": _run_id(root)})
    try:
        if current.exists():
            current.rename(previous)
        root.rename(current)
    except BaseException:
        _recover(output, settings.study_name)
        raise
    _recover(output, settings.study_name)
    return current
