"""Publication interruption and interprocess locking, independent of simulation."""

import subprocess
import sys
from pathlib import Path

import pytest
from helpers import SANITY

from riskonomix.config import load_settings
from riskonomix.persistence import (
    BUNDLE_SCHEMA_VERSION,
    new_bundle,
    read_json,
    refresh_manifest,
    stage_status,
    verify_bundle,
    write_json,
)
from riskonomix.publication import experiment_lock, publish_bundle


def staged(settings, source):
    root = new_bundle(settings, SANITY.read_text(), source)
    for stage in (
        "inputs",
        "clinical_calibration",
        "detection_calibration",
        "histories",
        "models",
        "predictions",
        "clinical",
        "valuation",
        "diagnostics",
    ):
        stage_status(root, stage, "complete")
    stage_status(root, "analysis", "not_requested")
    refresh_manifest(root)
    return root


@pytest.fixture
def experiment(tmp_path):
    return load_settings(
        SANITY, {"execution.output_root": str(tmp_path), "presentation.render": False}
    )


@pytest.mark.parametrize("installed", [False, True])
@pytest.mark.parametrize("older_schema", [False, True])
def test_recover_interrupted_directory_replacement(experiment, installed, older_schema):
    settings, source = experiment
    output = Path(settings.execution.output_root)
    with experiment_lock(settings):
        old = publish_bundle(staged(settings, source), settings)
    old_id = read_json(old / "metadata/provenance.json")["run_id"]
    if older_schema:
        manifest = read_json(old / "metadata/manifest.json")
        manifest["schema_version"] = BUNDLE_SCHEMA_VERSION - 1
        write_json(old / "metadata/manifest.json", manifest)
    pending = staged(settings, source)
    new_id = read_json(pending / "metadata/provenance.json")["run_id"]
    work = pending.parent
    write_json(work / "publication.json", {"run_id": new_id})
    old.rename(work / "previous")
    if installed:
        pending.rename(old)
    with experiment_lock(settings):
        assert read_json(old / "metadata/provenance.json")["run_id"] == (
            new_id if installed else old_id
        )
    assert not (work / "previous").exists()
    assert not (work / "publication.json").exists()
    if not installed:
        assert pending.is_dir()  # Completed new numerical data are retained.
    assert old == output / settings.study_name


def test_failed_rename_restores_previous_result(experiment, monkeypatch):
    settings, source = experiment
    with experiment_lock(settings):
        current = publish_bundle(staged(settings, source), settings)
    original = read_json(current / "metadata/provenance.json")["run_id"]
    pending = staged(settings, source)
    rename = Path.rename

    def fail_install(self, target):
        if self == pending:
            raise OSError("injected interrupted install")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", fail_install)
    with experiment_lock(settings), pytest.raises(OSError, match="interrupted install"):
        publish_bundle(pending, settings)
    assert read_json(current / "metadata/provenance.json")["run_id"] == original
    assert pending.is_dir()


@pytest.mark.integration
def test_concurrent_writer_rejected_and_lock_released(experiment, tmp_path):
    settings, _ = experiment
    config = tmp_path / "settings.json"
    config.write_text(settings.model_dump_json())
    script = """
import sys
from pathlib import Path
from riskonomix.config import Settings
from riskonomix.publication import experiment_lock
settings = Settings.model_validate_json(Path(sys.argv[1]).read_text())
try:
    with experiment_lock(settings):
        print('acquired')
except ValueError as exc:
    print(str(exc))
    sys.exit(2)
"""
    with experiment_lock(settings):
        blocked = subprocess.run(
            [sys.executable, "-c", script, str(config)],
            capture_output=True,
            text=True,
            timeout=20,
        )
    assert blocked.returncode == 2
    assert "active writer" in blocked.stdout
    released = subprocess.run(
        [sys.executable, "-c", script, str(config)],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert released.returncode == 0 and "acquired" in released.stdout


def test_unrelated_output_directory_is_never_replaced(experiment):
    settings, _ = experiment
    current = Path(settings.execution.output_root) / settings.study_name
    current.mkdir()
    (current / "unrelated.txt").write_text("keep")
    with pytest.raises((ValueError, FileNotFoundError)), experiment_lock(settings):
        pytest.fail("Unmanaged destination accepted")
    assert (current / "unrelated.txt").read_text() == "keep"


def test_new_run_replaces_older_publication_without_reading_or_migrating_it(experiment):
    settings, source = experiment
    with experiment_lock(settings):
        previous = publish_bundle(staged(settings, source), settings)
    old_id = read_json(previous / "metadata/provenance.json")["run_id"]
    manifest = read_json(previous / "metadata/manifest.json")
    manifest["schema_version"] = BUNDLE_SCHEMA_VERSION - 1
    write_json(previous / "metadata/manifest.json", manifest)
    with pytest.raises(ValueError, match="Unsupported bundle schema"):
        verify_bundle(previous)
    with experiment_lock(settings):
        failed = staged(settings, source)
        stage_status(failed, "predictions", "failed", "test failure")
        refresh_manifest(failed)
        assert publish_bundle(failed, settings) == failed
    assert read_json(previous / "metadata/provenance.json")["run_id"] == old_id
    assert read_json(previous / "metadata/manifest.json") == manifest
    with experiment_lock(settings):
        current = publish_bundle(staged(settings, source), settings)
    assert current == previous
    assert read_json(current / "metadata/provenance.json")["run_id"] != old_id
    verify_bundle(current)
