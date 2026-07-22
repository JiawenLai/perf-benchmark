from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from perf_benchmark import __version__
from perf_benchmark.application import run_benchmark
from perf_benchmark.console_report import run_with_console
from perf_benchmark.config import (
    load_effective_config,
    parse_legacy_cli,
)
from perf_benchmark.config.schema_export import export_schema, write_schema
from perf_benchmark.dataset_stats import run_stats
from perf_benchmark.dataset_tools import (
    DATASET_TOOL_COMMANDS,
    add_dataset_tool_arguments,
    run_dataset_tool,
)
from perf_benchmark.results.export_cli import add_export_arguments, run_export
from perf_benchmark.sync_cli import add_sync_arguments, run_sync


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="perf-benchmark")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--debug", action="store_true")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("run", "validate"):
        child = subparsers.add_parser(command)
        child.add_argument("--config", required=True)
        child.add_argument("--set", action="append", default=[], metavar="PATH=VALUE")
    export = subparsers.add_parser("export")
    add_export_arguments(export)
    stats = subparsers.add_parser("stats")
    for argument in ("--config", "--dataset-path", "--output"):
        stats.add_argument(argument)
    stats.add_argument("--dataset-type", "--dataset", default="openai-messages")
    stats.add_argument("--max-samples", type=int, default=100_000)
    stats.add_argument("--no-html", action="store_true")
    schema = subparsers.add_parser("schema")
    schema.add_argument("--output")
    add_dataset_tool_arguments(subparsers)
    add_sync_arguments(subparsers)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return _main(argv)
    except KeyboardInterrupt:
        return 130
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2


def _main(argv: Sequence[str] | None = None) -> int:
    values = list(sys.argv[1:] if argv is None else argv)
    legacy_values = [value for value in values if value != "--debug"]
    if legacy_values and legacy_values[0] in {"dynamic", "multi-turn"}:
        if len(legacy_values) != len(values):
            logging.basicConfig(
                level=logging.DEBUG, format="%(asctime)s %(levelname)s %(name)s %(message)s"
            )
        return _run_config(parse_legacy_cli(legacy_values, base_dir=Path.cwd()))
    if values and (values[0] == "--config" or values[0].startswith("--config=")):
        legacy = argparse.ArgumentParser(prog="perf-benchmark")
        legacy.add_argument("--config", required=True)
        config_args = legacy.parse_args(values)
        return _run_config(load_effective_config(config_args.config))
    args = build_parser().parse_args(values)
    if args.debug:
        logging.basicConfig(
            level=logging.DEBUG, format="%(asctime)s %(levelname)s %(name)s %(message)s"
        )
    if args.command == "schema":
        content = export_schema()
        if args.output is None:
            print(content)
        else:
            write_schema(content, args.output)
        return 0
    if handler := {"export": run_export, "stats": run_stats, "sync-mysql": run_sync}.get(
        args.command
    ):
        return handler(args)
    if args.command in DATASET_TOOL_COMMANDS:
        return run_dataset_tool(args)
    config = load_effective_config(args.config, overrides=args.set)
    return 0 if args.command == "validate" else _run_config(config)


def _run_config(config) -> int:
    logging.getLogger(__name__).debug("benchmark_start")
    result = run_with_console(config, run_benchmark)
    if any(not trial.summary.succeeded and trial.summary.failed for trial in result.trials):
        return 4
    return 3 if any(not trial.summary.sla.passed for trial in result.trials) else 0
