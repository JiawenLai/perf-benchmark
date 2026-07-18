from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path

from perf_benchmark.application import run_benchmark
from perf_benchmark.config import load_effective_config, parse_legacy_cli
from perf_benchmark.config.schema_export import export_schema
from perf_benchmark.results.reports import ReportService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="perf-benchmark")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("run", "validate"):
        child = subparsers.add_parser(command)
        child.add_argument("--config", required=True)
        child.add_argument("--set", action="append", default=[], metavar="PATH=VALUE")
    export = subparsers.add_parser("export")
    export.add_argument("--db", required=True)
    export_ids = export.add_mutually_exclusive_group(required=True)
    export_ids.add_argument("--trial-id")
    export_ids.add_argument(
        "--run-ids",
        help="comma-separated run IDs for aligned comparison export",
    )
    export.add_argument("--format", required=True, choices=("csv", "xlsx", "html"))
    export.add_argument("--output", required=True)
    schema = subparsers.add_parser("schema")
    schema.add_argument("--output")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    values = list(sys.argv[1:] if argv is None else argv)
    if values and values[0] in {"dynamic", "multi-turn"}:
        asyncio.run(run_benchmark(parse_legacy_cli(values, base_dir=Path.cwd())))
        return 0
    if values and (values[0] == "--config" or values[0].startswith("--config=")):
        legacy = argparse.ArgumentParser(prog="perf-benchmark")
        legacy.add_argument("--config", required=True)
        config_args = legacy.parse_args(values)
        asyncio.run(run_benchmark(load_effective_config(config_args.config)))
        return 0
    args = build_parser().parse_args(values)
    if args.command == "schema":
        content = export_schema()
        if args.output is None:
            print(content)
        else:
            destination = Path(args.output)
            destination.parent.mkdir(parents=True, exist_ok=True)
            temporary = destination.with_suffix(f"{destination.suffix}.tmp")
            try:
                temporary.write_text(content, encoding="utf-8")
                temporary.replace(destination)
            finally:
                temporary.unlink(missing_ok=True)
        return 0
    if args.command == "export":
        service = ReportService(args.db)
        if args.run_ids:
            run_ids = tuple(item.strip() for item in args.run_ids.split(",") if item.strip())
            service.export_comparison(run_ids, args.format, args.output)
        else:
            service.export(args.trial_id, args.format, args.output)
        return 0
    config = load_effective_config(args.config, overrides=args.set)
    if args.command == "validate":
        return 0
    asyncio.run(run_benchmark(config))
    return 0
