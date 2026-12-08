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
    args = parser.parse_args(argv)
    started = time.monotonic()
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
