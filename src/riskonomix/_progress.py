"""Scoped terminal reporting; counters never participate in scientific state."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from typing import Any

from rich.console import Console, Group
from rich.live import Live
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

_current: ContextVar[Reporter | None] = ContextVar("riskonomix_progress", default=None)
_observer: ContextVar[Callable[[ProgressEvent], None] | None] = ContextVar(
    "riskonomix_observer", default=None
)
_active_step: ContextVar[tuple[str, str] | None] = ContextVar(
    "riskonomix_step", default=None
)

_cancelled: ContextVar[Callable[[], bool] | None] = ContextVar(
    "riskonomix_cancelled", default=None
)


class SimulationCancelled(RuntimeError):
    """Raised at a cooperative execution boundary; completed artifacts survive."""


@dataclass(frozen=True)
class ProgressEvent:
    kind: str
    label: str
    completed: int | None = None
    total: int | None = None
    unit: str = ""
    step_id: str | None = None
    state: str | None = None


def checkpoint() -> None:
    check = _cancelled.get()
    if check is not None and check():
        _cancelled.set(
            None
        )  # Allow failure preservation and manifest writes to finish.
        raise SimulationCancelled("Simulation cancelled")


def emit(
    kind: str,
    label: str,
    completed: int | None = None,
    total: int | None = None,
    unit: str = "",
    *,
    step_id: str | None = None,
    state: str | None = None,
) -> None:
    checkpoint()
    observer = _observer.get()
    active_step = _active_step.get()
    if observer is not None:
        observer(
            ProgressEvent(
                kind,
                label,
                completed,
                total,
                unit,
                step_id or (active_step[0] if active_step else None),
                state,
            )
        )


@contextmanager
def observe(
    callback: Callable[[ProgressEvent], None],
    *,
    cancelled: Callable[[], bool] | None = None,
) -> Generator[None]:
    """Subscribe to structured progress without parsing terminal output."""
    token, cancel_token = _observer.set(callback), _cancelled.set(cancelled)
    try:
        yield
    finally:
        _observer.reset(token)
        _cancelled.reset(cancel_token)


def finish_step(state: str = "completed") -> None:
    reporter = current()
    if reporter is not None and reporter.context:
        return
    active = _active_step.get()
    if active is not None and active[1] == "running":
        _active_step.set((active[0], state))
        emit("step", "", step_id=active[0], state=state)


def start_step(identifier: str) -> None:
    reporter = current()
    if reporter is not None and reporter.context:
        return
    if _active_step.get() == (identifier, "running"):
        return
    finish_step()
    _active_step.set((identifier, "running"))
    emit("step", "", step_id=identifier, state="running")


def duration(seconds: float) -> str:
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return (
        f"{hours:02}:{minutes:02}:{seconds:02}"
        if hours
        else f"{minutes:02}:{seconds:02}"
    )


def current() -> Reporter | None:
    reporter = _current.get()
    return reporter if reporter is not None and reporter.pid == os.getpid() else None


class Task:
    def __init__(
        self,
        label: str,
        total: int | None = None,
        unit: str = "",
        *,
        eta: bool = True,
        log: bool = True,
    ) -> None:
        self.label, self.total, self.unit = label, total, unit
        self.eta, self.log = eta, log
        self.completed = 0
        self.detail = ""
        self.started = time.monotonic()
        self.reporter = current()
        self.bar_id = None

    def __enter__(self) -> Task:
        emit("task", self.label, self.completed, self.total, self.unit)
        r = self.reporter
        if r is not None and r.enabled:
            self.bar_id = r.bars.add_task(
                "", total=self.total, percentage="  0%" if self.total else ""
            )
            r.tasks.append(self)
            r.show_active_bar()
            if not r.interactive and self.log and not r.context:
                r.console.print(Text(f"  {self.label} ..."))
        return self

    def update(self, advance: int = 0, *, detail: str | None = None) -> None:
        self.completed += advance
        if detail is not None:
            self.detail = detail
        emit("progress", self.label, self.completed, self.total, self.unit)
        r = self.reporter
        if r is not None and r.enabled and self.bar_id is not None:
            percentage = (
                f"{100 * self.completed / self.total:3.0f}%" if self.total else ""
            )
            r.bars.update(self.bar_id, completed=self.completed, percentage=percentage)

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc is not None:
            finish_step(
                "cancelled" if isinstance(exc, SimulationCancelled) else "failed"
            )
        r = self.reporter
        if r is None:
            return
        if exc is not None:
            r.failure_label = r.failure_label or self.label
        if not r.enabled:
            return
        r.tasks.pop()
        if self.bar_id is not None:
            r.bars.remove_task(self.bar_id)
        r.show_active_bar()
        if exc is None and self.log and not r.context:
            counts = (
                f" · {self.completed:,} {self.unit}" if self.total is not None else ""
            )
            detail = f" · {self.detail}" if self.detail else ""
            r.console.print(
                Text(
                    f"  Done: {self.label}{counts}{detail} · {duration(time.monotonic() - self.started)}"
                )
            )


class Reporter:
    def __init__(self, enabled: bool, console: Console | None = None) -> None:
        self.pid = os.getpid()
        self.enabled = enabled
        self.console = console or Console(stderr=True, highlight=False, soft_wrap=True)
        self.interactive = (
            self.console.is_terminal and not self.console.is_dumb_terminal
        )
        self.bars = Progress(
            SpinnerColumn(),
            BarColumn(bar_width=None),
            TextColumn("{task.fields[percentage]}"),
            console=self.console,
            auto_refresh=False,
        )
        self.tasks: list[Task] = []
        self.spinner = Spinner("dots", style="cyan")
        self.context = ""
        self.heading = ""
        self.failure_label: str | None = None
        self.bundle: Path | None = None
        self.messages: set[str] = set()

    def show_active_bar(self) -> None:
        counted = [task for task in self.tasks if task.total is not None]
        selected = counted[-1] if counted else None
        for task in self.tasks:
            if task.bar_id is not None:
                self.bars.update(task.bar_id, visible=task is selected)

    def render(self) -> Group:
        tasks = tuple(self.tasks)
        if not tasks:
            return Group()
        active = tasks[-1]
        counted = [task for task in tasks if task.total is not None]
        task = counted[-1] if counted else active
        elapsed = time.monotonic() - task.started
        counts = (
            f"{task.completed:,} / {task.total:,} {task.unit} · "
            if task.total is not None
            else ""
        )
        timing = f"Elapsed {duration(elapsed)}"
        if task.eta and task.completed and elapsed > 0 and self.console.width >= 90:
            rate = task.completed / elapsed
            timing += f" · {rate:,.1f} {task.unit}/s"
            if task.total is not None and task.completed < task.total:
                timing += (
                    f" · Remaining ~{duration((task.total - task.completed) / rate)}"
                )
        prefix = f"{self.context} · " if self.context else ""
        detail = task.detail
        if task is not active:
            detail = f"{active.label} · {active.detail} · Elapsed {duration(time.monotonic() - active.started)}"
        return Group(
            Text(prefix + task.label, style="cyan"),
            self.bars if task.total is not None else self.spinner,
            Text(counts + timing),
            Text(detail, style="dim"),
        )


@contextmanager
def session(enabled: bool, console: Console | None = None) -> Generator[Reporter]:
    existing = current()
    if existing is not None:
        yield existing
        return
    reporter = Reporter(enabled, console)
    token = _current.set(reporter)
    step_token = _active_step.set(None)
    live = Live(
        console=reporter.console,
        get_renderable=reporter.render,
        refresh_per_second=4,
        transient=True,
        redirect_stdout=False,
        redirect_stderr=False,
    )
    try:
        if enabled and reporter.interactive:
            live.start()
        yield reporter
    except BaseException as exc:
        live.stop()
        label = reporter.failure_label or reporter.heading or "study"
        state = "Interrupted" if isinstance(exc, KeyboardInterrupt) else "Failed"
        reporter.console.print(Text(f"{state} during {label}.", style="red"))
        if reporter.bundle is not None:
            reporter.console.print(Text(f"Partial bundle: {reporter.bundle}"))
        raise
    finally:
        live.stop()
        _current.reset(token)
        _active_step.reset(step_token)


def operation(mode: str) -> Callable:
    """Wrap public execution without changing its call signature or nested sessions."""

    def decorate(function: Callable) -> Callable:
        @wraps(function)
        def wrapped(self: Any, *args: Any, **kwargs: Any) -> Any:
            if current() is not None:
                return function(self, *args, **kwargs)
            if hasattr(self, "settings"):
                config = self.settings.model_dump(mode="json")
                if kwargs.get("overrides"):
                    from riskonomix.config import (
                        Settings,
                        expand_overrides,
                        merge_checked,
                    )

                    config = Settings.model_validate(
                        merge_checked(config, expand_overrides(kwargs["overrides"]))
                    ).model_dump(mode="json")
            else:
                config = json.loads(
                    (self.output_dir / "metadata/config.json").read_text()
                )
            with session(config["execution"]["progress"]):
                introduction(config, mode)
                return function(self, *args, **kwargs)

        return wrapped

    return decorate


def introduction(config: Mapping[str, Any], mode: str = "Run study") -> None:
    r = current()
    if r is None or not r.enabled:
        return
    r.console.print(Text(f"Riskonomix · {config['study_name']} · {mode}", style="bold"))
    if mode == "Create report":
        return
    p, e, screening = config["population"], config["execution"], config["screening"]
    if config.get("strategy_specs"):
        from riskonomix.config import Settings

        settings = Settings.model_validate(config)
        r.console.print(
            Text(
                "Strategies: "
                + " · ".join(settings.strategy_label(s) for s in settings.strategies)
            )
        )
        r.console.print(
            Text(
                f"Evaluation: {p['cohort_n'] * p['replications']:,} women · {p['replications']} replications"
            )
        )
        return
    descriptions = []
    for strategy in config["strategies"]:
        if strategy == "conventional":
            descriptions.append(
                f"Conventional screening (every {screening['conventional_interval_years']:g} years, "
                f"ages {screening['start_age']:g}–{screening['stop_age']:g})"
            )
        else:
            slot = config["models"][strategy]
            model = slot["definition"]
            if model["generator"] == "roc_curve":
                description = f"ROC construction · {model['label']}"
            elif model["generator"] == "empirical_scores":
                description = "Empirical score distribution"
            else:
                metric = "C-index" if model["generator"] == "gaussian_cindex" else "AUC"
                description = f"{metric} {model['target']:.2f}"
            descriptions.append(f"{model['label']} ({description})")
    r.console.print(Text("Strategies: " + " · ".join(descriptions)))
    r.console.print(
        Text(
            f"Experiment: {p['cohort_n'] * p['replications']:,} women · "
            f"{p['replications']:,} replications × {p['cohort_n']:,}"
        )
    )
    from riskonomix.config import Settings
    from riskonomix.preparation import prediction_preparation

    populations = prediction_preparation(Settings.model_validate(config))
    r.console.print(
        Text(
            f"Prediction samples: {populations.calibration_n:,} calibration · {populations.validation_n:,} validation"
        )
    )
    r.console.print(
        Text(
            f"Execution: batches of {e['chunk_size']:,} women · {e['workers']} workers"
        )
    )
    analyses = []
    for name in config["analyses"]:
        analyses.append(
            f"Valuation PSA ({config['psa']['draws']:,} price draws)"
            if name == "valuation_psa"
            else "Sensitivity analysis (configured scenario catalog)"
        )
    r.console.print(Text("Analyses: " + (" · ".join(analyses) or "None")))


def strategy_label(strategy: str) -> str:
    return strategy.replace("_", " ")


def stage(label: str) -> None:
    emit("stage", label)
    r = current()
    if r is not None:
        if r.enabled and r.heading != label and not r.context:
            r.console.print()
            r.console.print(Text(label, style="bold"))
        r.heading = label


def output(path: Path) -> None:
    emit("bundle", str(path.resolve()))
    r = current()
    if r is not None and r.bundle is None:
        r.bundle = path.resolve()
        notice(f"Bundle: {r.bundle}")


def detail(message: str) -> None:
    r = current()
    if r is not None and r.enabled:
        if r.tasks:
            r.tasks[-1].update(detail=message)
        if not r.interactive and not r.context:
            r.console.print(Text(f"  {message}", style="dim"))


def notice(message: str, *, warning: bool = False) -> None:
    emit("warning" if warning else "notice", message)
    r = current()
    if r is not None and (r.enabled or warning):
        if warning and message in r.messages:
            return
        if r.context and not warning:
            if r.tasks:
                r.tasks[-1].update(detail=message)
            return
        r.messages.add(message)
        r.console.print(Text(message, style="yellow" if warning else "dim"))


@contextmanager
def context(label: str) -> Generator[None]:
    r = current()
    previous = r.context if r is not None else ""
    previous_heading = r.heading if r is not None else ""
    if r is not None:
        r.context = label
        if r.enabled and not r.interactive:
            r.console.print(Text(f"  {label} ..."))
    try:
        yield
    finally:
        if r is not None:
            r.context = previous
            r.heading = previous_heading


def task(
    label: str,
    total: int | None = None,
    unit: str = "",
    *,
    eta: bool = True,
    log: bool = True,
) -> Task:
    return Task(label, total, unit, eta=eta, log=log)


def track[T](
    iterable: Iterable[T],
    label: str,
    total: int,
    unit: str,
    *,
    eta: bool = True,
    log: bool = True,
    describe: Callable[[T], str] | None = None,
) -> Iterator[T]:
    r = current()
    if (
        (r is None or not r.enabled)
        and _observer.get() is None
        and _cancelled.get() is None
    ):
        yield from iterable
        return
    step = max(1, min(1024, total // 200))
    with task(label, total, unit, eta=eta, log=log) as active:
        pending = 0
        for item in iterable:
            if describe is not None:
                active.update(detail=describe(item))
            yield item
            pending += 1
            if pending >= step:
                active.update(pending)
                pending = 0
        active.update(pending)
        active.detail = ""


def activity(label: str, *, log: bool = False) -> Callable:
    def decorate(function: Callable) -> Callable:
        @wraps(function)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            with task(label, eta=False, log=log):
                return function(*args, **kwargs)

        return wrapped

    return decorate


def results_table(
    summary: Any, config: Mapping[str, Any], elapsed: float, root: Path, failed: bool
) -> None:
    console = Console(highlight=False, soft_wrap=True)
    economics = config["economics"]
    console.print(
        Text("Run finished with failures" if failed else "Run complete", style="bold")
    )
    console.print(
        Text(
            f"Discounted lifetime means per woman · {economics['price_year']} {economics['currency']}"
        )
    )
    table = Table(box=None, padding=(0, 2), collapse_padding=True)
    table.add_column("Strategy")
    table.add_column("Cost", justify="right")
    table.add_column("QALYs", justify="right")
    from riskonomix.config import Settings

    settings = Settings.model_validate(config)
    for row in summary.iter_rows(named=True):
        table.add_row(
            settings.strategy_label(row["strategy"]),
            f"${row['cost']:,.2f}",
            f"{row['qaly']:.3f}",
        )
    console.print(table)
    console.print(Text(f"Elapsed: {duration(elapsed)}"))
    console.print(Text(f"Saved bundle: {root.resolve()}"))
    if (root / "report.html").is_file():
        console.print(Text(f"Report: {(root / 'report.html').resolve()}"))
