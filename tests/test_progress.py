"""Progress counts completed work without altering study or artifact semantics."""

import hashlib
from io import StringIO
from pathlib import Path

import pytest
from rich.console import Console

from riskonomix import Study
from riskonomix import _progress as progress
from riskonomix.clinical import History
from riskonomix.persistence import file_digest
from riskonomix.study import ChunkResult, prepare_histories

CONFIG = Path(__file__).resolve().parents[1] / "config/verification/sanity_check.toml"


def population_settings(**overrides):
    return Study.from_toml(
        CONFIG,
        overrides={
            "population.calibration_n": 5,
            "population.validation_n": 5,
            "population.cohort_n": 5,
            "population.replications": 2,
            "execution.workers": 1,
            "execution.chunk_size": 3,
            **overrides,
        },
    ).settings


def candidate_chunk(args):
    _, role, replication, start, end, _ = args
    return ChunkResult(
        [
            History(
                f"{role}:{replication}:{number}",
                role,
                replication,
                number,
                50,
                100,
                None,
                None,
                number not in (1, 5),
                (),
                (),
                (),
                (),
                (),
            ).to_dict()
            for number in range(start, end)
        ],
        reused=True,
    )


def observe_tasks(monkeypatch):
    tasks = []
    enter = progress.Task.__enter__

    def observed(self):
        tasks.append(self)
        return enter(self)

    monkeypatch.setattr(progress.Task, "__enter__", observed)
    return tasks


def test_replacement_rounds_retain_one_counter_and_partial_batches(monkeypatch):
    monkeypatch.setattr("riskonomix.study._prepare_chunk", candidate_chunk)
    tasks = observe_tasks(monkeypatch)
    stream = StringIO()
    with progress.session(True, Console(file=stream, width=200)):
        histories, diagnostics = prepare_histories(population_settings())
    assert len(tasks) == 4
    assert [task.completed for task in tasks] == [5] * 4
    assert [task.total for task in tasks] == [5] * 4
    assert len(histories) == 20
    assert all(
        row == {"retained": 5, "candidates": 7, "excluded_before_entry": 2}
        for row in diagnostics.values()
    )
    assert [h.candidate for h in histories[:5]] == [0, 2, 3, 4, 6]
    log = stream.getvalue()
    assert log.count("replacement round 1") == 4
    assert log.count("replacement round 2") == 4
    assert log.count("4/4 batches reused") == 4
    assert "replication 1/2" in log and "replication 2/2" in log
    assert "Prepare evaluation women" in log
    assert "\x1b" not in log and "\r" not in log


def test_candidate_limit_failure_keeps_partial_count_and_stage(monkeypatch, tmp_path):
    monkeypatch.setattr("riskonomix.study._prepare_chunk", candidate_chunk)
    tasks = observe_tasks(monkeypatch)
    stream = StringIO()
    with pytest.raises(ValueError, match="candidate limit"):
        with progress.session(True, Console(file=stream, width=200)) as reporter:
            progress.output(tmp_path)
            prepare_histories(
                population_settings(**{"population.max_candidate_multiplier": 1})
            )
    assert tasks[0].completed == 4
    assert not reporter.tasks
    assert progress.current() is None
    assert "Failed during Prepare prediction calibration women" in stream.getvalue()
    assert f"Partial bundle: {tmp_path}" in stream.getvalue()
    assert "Done:" not in stream.getvalue()


@pytest.mark.parametrize("width", [50, 120])
def test_rendering_retains_counts_during_atomic_work_and_adapts_to_width(width):
    stream = StringIO()
    console = Console(file=stream, width=width, color_system=None)
    with progress.session(True, console) as reporter:
        with progress.task("Save clinical tables", 5, "tables", eta=False) as task:
            task.update(2)
            with progress.task("Write health_intervals · 40,000 rows", log=False):
                with console.capture() as capture:
                    console.print(reporter.render())
                rendered = capture.get()
                assert "2 / 5 tables" in rendered
                assert "40%" in rendered
                assert "Write health_intervals" in rendered
                assert "Remaining" not in rendered
        with progress.task("Value alive intervals", 10_000_000, "intervals") as task:
            task.started -= 100
            task.update(6_500_000)
            with console.capture() as capture:
                console.print(reporter.render())
            rendered = capture.get()
            assert "6,500,000 / 10,000,000 intervals" in rendered
            assert "65%" in rendered
            assert "Elapsed" in rendered
            assert ("Remaining ~" in rendered) == (width >= 90)
            assert ("intervals/s" in rendered) == (width >= 90)


def test_unknown_empty_nested_and_disabled_progress(monkeypatch):
    stream = StringIO()
    console = Console(file=stream, width=200)
    with progress.session(True, console) as reporter:
        with progress.context("Sensitivity target 1/2 · 0.7"):
            with progress.session(True) as nested:
                assert nested is reporter
                progress.stage("Hidden child stage")
                with progress.task("Optimize curves"):
                    with console.capture() as capture:
                        console.print(reporter.render())
                    assert "Sensitivity target 1/2" in capture.get()
                    assert "%" not in capture.get()
                assert list(progress.track([], "Empty events", 0, "events")) == []
        monkeypatch.setattr(progress.os, "getpid", lambda: reporter.pid + 1)
        assert progress.current() is None
    assert "Hidden child stage" not in stream.getvalue()
    assert "Done: Optimize curves" not in stream.getvalue()
    monkeypatch.undo()
    stream = StringIO()
    with progress.session(False, Console(file=stream)):
        progress.stage("Hidden")
        progress.notice("Hidden reuse")
        assert list(progress.track(range(4), "Hidden bar", 4, "women")) == list(
            range(4)
        )
        progress.notice("Clinical target mismatch", warning=True)
    assert stream.getvalue().strip() == "Clinical target mismatch"


def test_interruption_closes_live_display_and_preserves_failure_location(tmp_path):
    stream = StringIO()
    console = Console(file=stream, force_terminal=True, width=100)
    with pytest.raises(KeyboardInterrupt):
        with progress.session(True, console) as reporter:
            progress.output(tmp_path)
            with progress.task("Value alive intervals", 20, "intervals") as task:
                task.update(3)
                raise KeyboardInterrupt
    assert progress.current() is None
    assert not reporter.tasks
    assert not console._live_stack
    assert "Interrupted during Value alive intervals" in stream.getvalue()
    assert "Partial bundle:" in stream.getvalue()


@pytest.mark.parametrize("size", [0, 2 * 1024 * 1024 + 37])
def test_hashing_counts_actual_bytes_and_preserves_digest(tmp_path, monkeypatch, size):
    content = (b"abcdef" * (size // 6 + 1))[:size]
    path = tmp_path / "artifact.parquet"
    path.write_bytes(content)
    expected = hashlib.sha256(content).hexdigest()
    tasks = observe_tasks(monkeypatch)

    def forbidden_read_bytes(self):
        raise AssertionError("Hashing must use bounded reads")

    monkeypatch.setattr(Path, "read_bytes", forbidden_read_bytes)
    with progress.session(True, Console(file=StringIO())):
        assert file_digest(path) == expected
    assert tasks[0].completed == tasks[0].total == size


def test_large_counters_update_in_bounded_increments(monkeypatch):
    updates = []
    original = progress.Task.update

    def counted(self, advance=0, **kwargs):
        updates.append(advance)
        return original(self, advance, **kwargs)

    monkeypatch.setattr(progress.Task, "update", counted)
    with progress.session(True, Console(file=StringIO())):
        assert sum(
            progress.track(range(100_000), "Synthetic intervals", 100_000, "intervals")
        ) == sum(range(100_000))
    assert sum(updates) == 100_000
    assert max(updates) <= 1024
    assert len(updates) <= 202
