"""Typed, import-safe commands backed by the public Python interface."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Annotated

import polars as pl
import typer

from riskonomix import StageError, StudyResults
from riskonomix import _progress as progress
from riskonomix.catalog import default_settings, read_configuration
from riskonomix.inspection import inspect_bundle

app = typer.Typer(
    help="Configure prediction models and compare screening strategies.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)
config_app = typer.Typer(help="Inspect resolved configuration without simulation.")
app.add_typer(config_app, name="config")
Overrides = Annotated[
    list[str] | None,
    typer.Option(
        "--set", help="Override a setting with PATH=JSON; repeat for multiple settings."
    ),
]
Configuration = Annotated[
    Path,
    typer.Option(
        "--config",
        exists=True,
        dir_okay=False,
        help="TOML experiment or resolved JSON configuration.",
    ),
]


def parse_overrides(values: list[str] | None) -> dict:
    result = {}
    for value in values or []:
        key, separator, raw = value.partition("=")
        if not separator or not key or key in result:
            raise ValueError("Each override must be a unique PATH=JSON pair")
        result[key] = json.loads(raw)
    return result


@app.command("init")
def initialize(destination: Path = Path("riskonomix.json")) -> None:
    """Write the 10,000-woman quick-start configuration without running it."""
    with destination.open("x") as stream:
        stream.write(default_settings().model_dump_json(indent=2) + "\n")
    typer.echo(str(destination))


@app.command()
def validate(config: Configuration, set_values: Overrides = None) -> None:
    """Validate settings, file schemas and coverage; never prepare or simulate."""
    study = read_configuration(config, parse_overrides(set_values))
    study.validate()
    typer.echo(
        "Configuration and input validation passed. Scientific calibration has not run."
    )


@config_app.command("show")
def show_config(config: Configuration, set_values: Overrides = None) -> None:
    """Print the full resolved settings as JSON."""
    typer.echo(
        read_configuration(
            config, parse_overrides(set_values)
        ).settings.model_dump_json(indent=2)
    )


@app.command()
def run(config: Configuration, set_values: Overrides = None) -> None:
    """Prepare scores, simulate selected strategies and save results."""
    started = time.monotonic()
    study = read_configuration(config, parse_overrides(set_values))
    if (
        study.settings.execution.artifacts == "detailed"
        or study.settings.execution.use_cache
    ):
        typer.echo(
            "Detailed artifacts or scientific caching enabled: storage can reach gigabytes.",
            err=True,
        )
    result = study.run()
    failed = any(s["status"] == "failed" for s in result.statuses().values())
    progress.results_table(
        result.summary(),
        study.settings.model_dump(mode="json"),
        time.monotonic() - started,
        result.output_dir,
        failed,
    )
    if failed:
        raise typer.Exit(1)


@app.command("inspect")
def inspect_result(bundle: Path) -> None:
    """Read and verify a saved result without simulation or modification."""
    try:
        result = inspect_bundle(bundle)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Inspection failed: invalid JSON: {exc}") from exc
    except pl.exceptions.PolarsError as exc:
        raise ValueError(f"Inspection failed: invalid Parquet: {exc}") from exc
    except (ValueError, KeyError, OSError, AssertionError) as exc:
        raise ValueError(f"Inspection failed: {exc}") from exc
    typer.echo(json.dumps(result, indent=2, allow_nan=False))


@app.command()
def report(bundle: Path) -> None:
    """Regenerate the offline report from saved numerical results."""
    result = StudyResults.load(bundle)
    path = result.render_report()
    if path is None:
        raise ValueError(
            f"Report failed; see {result.output_dir / 'metadata/stage_statuses.json'}"
        )
    typer.echo(str(path))


@app.command()
def reanalyze(
    bundle: Path,
    set_values: Overrides = None,
    output: Annotated[
        Path | None,
        typer.Option(help="Root for the derived result; the source is preserved."),
    ] = None,
) -> None:
    """Change comparisons/WTP from saved outcomes; never resimulate or redraw prices."""
    result = StudyResults.load(bundle).reanalyze(
        parse_overrides(set_values), output_root=output
    )
    typer.echo(str(result.output_dir))


@app.command()
def serve(
    data: Annotated[Path, typer.Option(envvar="RISKONOMIX_DATA_DIR")] = Path(
        ".riskonomix/app-data"
    ),
    host: str = "127.0.0.1",
    port: Annotated[int, typer.Option(min=1, max=65535)] = 8000,
    schema: Annotated[
        Path | None,
        typer.Option(help="Export OpenAPI and exit without starting a server."),
    ] = None,
) -> None:
    """Serve the local browser application (included in the Docker image)."""
    try:
        import uvicorn

        from riskonomix.web.app import create_app
    except ImportError as exc:
        raise ValueError(
            "Web dependencies are required; install riskonomix[web] or use the Docker image"
        ) from exc
    application = create_app(data)
    if schema is not None:
        schema.write_text(json.dumps(application.openapi(), indent=2) + "\n")
        return
    typer.echo(f"Riskonomix: http://localhost:{port} · Data: {data.resolve()}")
    uvicorn.run(application, host=host, port=port, workers=1)


def main(argv: list[str] | None = None) -> int:
    try:
        app(args=argv, prog_name="riskonomix", standalone_mode=True)
        return 0
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1
    except KeyboardInterrupt:
        return 130
    except (ValueError, KeyError, OSError, StageError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
