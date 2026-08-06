from __future__ import annotations

import argparse
import logging
from perf_benchmark.results.evidence import iter_sweep_point_evidence
import sys
from collections.abc import Sequence

from perf_benchmark import __version__
from perf_benchmark.application import run_benchmark
from perf_benchmark.application.components import freeze_plugin_registries
from perf_benchmark.cli.direct_config import (
    add_direct_config_arguments,
    direct_config_defaults,
    direct_config_overrides,
)
from perf_benchmark.cli.commands.run_console import run_with_console
from perf_benchmark.config import load_effective_config
from perf_benchmark.cli.commands.dataset_stats import run_stats
from perf_benchmark.cli.commands.export import add_export_arguments, run_export
from perf_benchmark.cli.commands.sync import add_sync_arguments, run_sync


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="perf-benchmark")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--debug", action="store_true")
    subparsers = parser.add_subparsers(dest="command", required=True)
    run = subparsers.add_parser("run")
    run.add_argument("--config", help="optional base TOML configuration")
    run.add_argument("--set", action="append", default=[], metavar="PATH=VALUE")
    run.add_argument(
        "--metadata",
        action="append",
        nargs="+",
        default=[],
        metavar="KEY=VALUE",
        help="metadata fields, for example: --metadata cpu=x86 gpu=H20 gpu_count=8",
    )
    add_direct_config_arguments(run)
    export = subparsers.add_parser("export")
    add_export_arguments(export)
    stats = subparsers.add_parser("stats")
    for argument in ("--config", "--dataset-path", "--output"):
        stats.add_argument(argument)
    stats.add_argument("--dataset-adapter", default="openai-messages")
    stats.add_argument("--max-samples", type=int, default=100_000)
    stats.add_argument("--no-html", action="store_true")
    generation = subparsers.add_parser("profile-generation")
    generation.add_argument("--config", required=True)
    generation.add_argument("--output", required=True)
    generation.add_argument("--tokenizer-path")
    generation.add_argument("--trust-remote-code", action="store_true")
    generation.add_argument("--max-samples", type=int, default=100_000)
    generation.add_argument("--max-shapes", type=int, default=10_000)
    plan = subparsers.add_parser("run-plan")
    plan.add_argument("--file", required=True)
    plan.add_argument("--dry-run", action="store_true")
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
    args = build_parser().parse_args(values)
    if args.debug:
        logging.basicConfig(
            level=logging.DEBUG, format="%(asctime)s %(levelname)s %(name)s %(message)s"
        )
    if handler := {
        "export": run_export,
        "stats": run_stats,
        "sync-remote": run_sync,
    }.get(args.command):
        freeze_plugin_registries()
        return handler(args)
    if args.command == "profile-generation":
        from perf_benchmark.cli.commands.generation_profile import create_generation_profile

        create_generation_profile(
            load_effective_config(args.config),
            args.output,
            tokenizer_path=args.tokenizer_path,
            trust_remote_code=args.trust_remote_code,
            max_samples=args.max_samples,
            max_shapes=args.max_shapes,
        )
        return 0
    if args.command == "run-plan":
        from perf_benchmark.cli.commands.run_plan import run_plan

        return run_plan(args)
    direct = direct_config_defaults(
        config_path=args.config,
        overrides=args.set,
        direct=direct_config_overrides(args),
    )
    config = load_effective_config(
        args.config,
        overrides=args.set,
        direct_overrides=direct,
    )
    return _run_config(config)


def _run_config(config) -> int:
    logging.getLogger(__name__).debug("benchmark_start")
    result = run_with_console(config, run_benchmark)
    if any(not trial.summary.succeeded and trial.summary.failed for trial in result.trials):
        return 4
    point_qualification: list[bool] = []
    if getattr(result, "result_db", None) is not None:
        point_qualification = [
            evidence.point_qualified is True
            for evidence in iter_sweep_point_evidence(result.result_db, run_id=result.run_id)
        ]
    qualification_failed = (
        not all(point_qualification)
        if point_qualification
        else any(
            not trial.summary.sweep_guard.passed or not trial.summary.sweep_qualified
            for trial in result.trials
        )
    )
    return 3 if qualification_failed else 0
