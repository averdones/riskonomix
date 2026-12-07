"""Import-safe command-line driver with no scientific parameter values."""

import argparse
import json
import sys
import time
from pathlib import Path

from riskonomix import StageError, Study, StudyResults
from riskonomix import _progress as progress
from riskonomix.inspection import inspect_bundle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="riskonomix",
        description="Risk generation and screening cost-effectiveness simulation",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("--config", required=True)
    run.add_argument("--set", action="append", default=[], metavar="PATH=JSON")
    run.add_argument(
        "--reanalyze-from",
        type=Path,
        metavar="BUNDLE",
        help="Analyze saved outcomes and price draws; never simulate",
    )
    report = commands.add_parser("report")
    report.add_argument("bundle")
    inspect = commands.add_parser(
        "inspect", help="Check a saved bundle without changes"
    )
    inspect.add_argument("bundle")
    model_map = commands.add_parser(
        "model-map", help="Generate or check the source-checkout diagram catalogue"
    )
    destination = model_map.add_mutually_exclusive_group(required=True)
    destination.add_argument("--output", type=Path, metavar="PATH")
    destination.add_argument("--check", type=Path, metavar="PATH")
    inputs = commands.add_parser("inputs", help="Maintain source-derived input tables")
    inputs_commands = inputs.add_subparsers(dest="inputs_command", required=True)
    convert = inputs_commands.add_parser("convert")
    convert.add_argument("--source", required=True, type=Path)
    convert.add_argument("--destination", type=Path)
    convert.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    started = time.monotonic()
    if args.command == "model-map":
        from riskonomix.model_map import model_map_text

        try:
            text = model_map_text()
            if args.check is not None:
                if args.check.read_text() != text:
                    print(f"Model map is stale: {args.check}", file=sys.stderr)
                    return 1
                print(f"Model map is current: {args.check}")
            else:
                args.output.write_text(text)
                print(args.output)
            return 0
        except (ValueError, OSError, KeyError) as exc:
            print(f"Model-map export failed: {exc}", file=sys.stderr)
            return 1
    if args.command == "inputs":
        try:
            from riskonomix.inputs import convert_inputs

            result = convert_inputs(args.source, args.destination, check=args.check)
            print(
                json.dumps(
                    result,
                    indent=2,
                )
            )
            return 0
        except (ValueError, OSError, ImportError) as exc:
            print(
                f"Input conversion failed: {exc}. Install the inputs extra if a conversion dependency is unavailable.",
                file=sys.stderr,
            )
            return 1
    if args.command == "inspect":
        try:
            print(json.dumps(inspect_bundle(args.bundle), indent=2, allow_nan=False))
            return 0
        except Exception as exc:
            print(
                f"Inspection failed for {args.bundle}: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            return 1
    try:
        if args.command == "report":
            root = Path(args.bundle)
            config = json.loads((root / "metadata/config.json").read_text())
            with progress.session(config["execution"]["progress"]):
                progress.introduction(config, "Create report")
                progress.output(root)
                results = StudyResults.load(args.bundle)
                path = results.render_report()
            if path is None:
                print(
                    f"Report failed; see {results.output_dir / 'metadata' / 'stage_statuses.json'}",
                    file=sys.stderr,
                )
                return 1
            print(path)
            return 0
        overrides = {}
        for value in args.set:
            key, separator, raw = value.partition("=")
            if not separator or key in overrides:
                raise ValueError("Each override must be a unique PATH=JSON pair")
            overrides[key] = json.loads(raw)
        study = Study.from_toml(args.config, overrides=overrides)
        if args.reanalyze_from is not None:
            from riskonomix.reanalysis import reanalyze

            results = reanalyze(study, args.reanalyze_from)
        else:
            results = study.run()
        statuses = json.loads(
            (results.output_dir / "metadata" / "stage_statuses.json").read_text()
        )
        failed = any(item["status"] == "failed" for item in statuses.values())
        progress.results_table(
            results.summary(),
            study.settings.model_dump(mode="json"),
            time.monotonic() - started,
            results.output_dir,
            failed,
        )
        return int(failed)
    except KeyboardInterrupt:
        return 130
    except (ValueError, KeyError, OSError, StageError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
