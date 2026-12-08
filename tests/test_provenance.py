"""Saved code identity follows the imported checkout and stays observational."""

import hashlib
import subprocess

import pytest
from helpers import SANITY

import riskonomix.persistence as persistence
from riskonomix.config import load_settings


@pytest.mark.integration
def test_bundle_records_checkout_identity_independently_of_working_directory(
    tmp_path, monkeypatch
):
    checkout = tmp_path / "checkout"
    package = checkout / "src/riskonomix"
    package.mkdir(parents=True)
    source = package / "persistence.py"
    source.write_text("# checkout identity fixture\n")
    lockfile = checkout / "uv.lock"
    lockfile.write_text("version = 1\n")

    def git(*args):
        return subprocess.run(
            ["git", "-C", str(checkout), *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init")
    git("add", "src", "uv.lock")
    git(
        "-c",
        "user.name=Riskonomix test",
        "-c",
        "user.email=riskonomix-test@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-m",
        "Record provenance fixture",
    )
    git("tag", "provenance-fixture")
    commit = git("rev-parse", "HEAD")
    monkeypatch.setattr(persistence, "__file__", str(source))
    monkeypatch.chdir(tmp_path)
    settings, sources = load_settings(
        SANITY, {"execution.output_root": str(tmp_path / "results")}
    )
    fingerprints = persistence.fingerprints(settings)
    bundle = persistence.new_bundle(settings, SANITY.read_text(), sources)
    provenance = persistence.read_json(bundle / "metadata/provenance.json")
    assert provenance["repository"] == {
        "commit": commit,
        "tags": ["provenance-fixture"],
        "dirty": False,
        "uv_lock_sha256": hashlib.sha256(lockfile.read_bytes()).hexdigest(),
    }

    # A tag at HEAD is not a clean release when tracked or untracked work differs.
    source.write_text("# modified checkout\n")
    modified = persistence.repository_provenance()
    assert modified is not None and modified["dirty"] is True
    source.write_text("# checkout identity fixture\n")
    (checkout / "experiment.toml").write_text('id = "uncommitted"\n')
    untracked = persistence.repository_provenance()
    assert untracked is not None and untracked["dirty"] is True
    assert persistence.fingerprints(settings) == fingerprints


def test_missing_git_is_explicitly_unavailable(tmp_path, monkeypatch):
    package = tmp_path / "src/riskonomix"
    package.mkdir(parents=True)
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(persistence, "__file__", str(package / "persistence.py"))

    def unavailable(*args, **kwargs):
        raise FileNotFoundError("git unavailable")

    monkeypatch.setattr(persistence.subprocess, "run", unavailable)
    assert persistence.repository_provenance() is None


def test_source_export_does_not_borrow_callers_git_repository(tmp_path, monkeypatch):
    package = tmp_path / "src/riskonomix"
    package.mkdir(parents=True)
    monkeypatch.setattr(persistence, "__file__", str(package / "persistence.py"))
    assert persistence.repository_provenance() is None
