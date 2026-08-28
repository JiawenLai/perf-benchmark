from __future__ import annotations

import argparse
import logging
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from perf_benchmark import __version__
from perf_benchmark.application.run.benchmark import run_benchmark
from perf_benchmark.cli.commands.dataset_stats import run_stats
from perf_benchmark.cli.commands.export import add_export_arguments, run_export
from perf_benchmark.cli.commands.run_console import headless_run_runner, run_with_console
from perf_benchmark.cli.commands.sync import add_sync_arguments, run_sync
from perf_benchmark.cli.commands.observe import add_observe_parser, run_observe
from perf_benchmark.cli.commands.tui import add_tui_parser, run_tui
from perf_benchmark.cli.direct_config import (
    add_direct_config_arguments,
    direct_config_overrides,
    render_config_help,
    split_direct_cli_argv,
)
from perf_benchmark.cli.errors import CliInputError, redact_runtime_secrets
from perf_benchmark.cli.logging_config import configure_logging, default_log_file
from perf_benchmark.config import load_effective_config
from perf_benchmark.results.evidence import iter_sweep_point_evidence


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="perf-benchmark")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="execute one Benchmark Definition")
    run.add_argument("--config", help="Benchmark Definition YAML (.yaml or .yml)")
    run.add_argument("--set", action="append", default=[], metavar="PATH=VALUE")
    run.add_argument(
        "--help-config",
        nargs="?",
        const="",
        metavar="SECTION",
        help="show the complete Benchmark Definition field catalog",
    )
    add_direct_config_arguments(run)
    _add_operational_arguments(run)

    stats = subparsers.add_parser("stats", help="inspect Dataset Statistics")
    stats.add_argument("--config", help="optional Benchmark Case YAML (.yaml or .yml)")
    stats.add_argument("--set", action="append", default=[], metavar="PATH=VALUE")
    stats.add_argument("--dataset-path")
    stats.add_argument("--dataset-profile")
    stats.add_argument("--unit-kind", choices=("independent", "session"), default=None)
    stats.add_argument("--work-dir")
    stats.add_argument("--output")
    stats.add_argument("--max-samples", type=int, default=100_000)
    stats.add_argument("--no-html", action="store_true")
    _add_operational_arguments(stats)

    export = subparsers.add_parser("export", help="export persisted benchmark facts")
    add_export_arguments(export)
    _add_operational_arguments(export)

    add_sync_arguments(subparsers)
    sync = subparsers.choices["sync"]
    _add_operational_arguments(sync)
    observe = add_observe_parser(subparsers)
    _add_operational_arguments(observe)
    web_parser = subparsers.add_parser("web", help="start the local Web control plane")
    web_parser.add_argument("--host", default="127.0.0.1")
    web_parser.add_argument("--port", type=int, default=8765)
    web_parser.add_argument("--state-dir", type=Path, default=Path(".perf-benchmark-web"))
    _add_operational_arguments(web_parser)
    tui_parser = add_tui_parser(subparsers)
    _add_operational_arguments(tui_parser)
    return parser


def _add_operational_arguments(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("logging")
    group.add_argument("--debug", action="store_true", help="include debug diagnostics")
    group.add_argument(
        "--log-file",
        default=default_log_file(),
        metavar="PATH",
        help="log file path; defaults to $PERF_LOG_DIR/perf-benchmark.log when set",
    )
    group.add_argument("--log-max-bytes", type=int, default=10 * 1024 * 1024)
    group.add_argument("--log-backup-count", type=int, default=5)


def main(argv: Sequence[str] | None = None) -> int:
    values = list(sys.argv[1:] if argv is None else argv)
    try:
        return _main(values)
    except KeyboardInterrupt:
        return 130
    except (CliInputError, ValidationError) as error:
        print(redact_runtime_secrets(error), file=sys.stderr)
        return 2
    except Exception as error:
        logging.getLogger(__name__).error("command_failed error_type=%s", type(error).__name__)
        if "--debug" in values:
            detail = "".join(traceback.format_exception(error))
            print(redact_runtime_secrets(detail), file=sys.stderr, end="")
        else:
            print(f"command failed: {redact_runtime_secrets(error)}", file=sys.stderr)
        return 1


def _main(values: Sequence[str]) -> int:
    argv = list(values)
    direct_tokens: tuple[str, ...] = ()
    if argv[:1] in (["run"], ["tui"]):
        try:
            argv, direct_tokens = split_direct_cli_argv(argv)
        except ValueError as error:
            raise CliInputError(str(error)) from error
    args = build_parser().parse_args(argv)
    if args.command in {"run", "tui"}:
        args.direct_cli_tokens = direct_tokens
    try:
        configure_logging(
            args.log_file,
            debug=args.debug,
            max_bytes=args.log_max_bytes,
            backup_count=args.log_backup_count,
            stream=not bool(args.log_file),
        )
    except ValueError as error:
        raise CliInputError(str(error)) from error
    if args.command == "run" and args.help_config is not None:
        try:
            rendered = render_config_help(args.help_config)
        except ValueError as error:
            raise CliInputError(str(error)) from error
        print(rendered)
        return 0
    handler = {
        "export": run_export,
        "stats": run_stats,
        "sync": run_sync,
        "observe": run_observe,
    }.get(args.command)
    if handler is not None:
        return handler(args)
    if args.command == "web":
        if not 0 < args.port <= 65535:
            raise CliInputError("web --port must be between 1 and 65535")
        from perf_benchmark.application.hosts.web_dashboard import run_web

        run_web(host=args.host, port=args.port, state_dir=args.state_dir)
        return 0
    if args.command == "tui":
        return run_tui(args)
    try:
        config = load_effective_config(
            args.config,
            overrides=args.set,
            direct_overrides=direct_config_overrides(args),
        )
    except ValueError as error:
        raise CliInputError(str(error)) from error
    return _run_config(config)


def _run_config(config) -> int:
    logging.getLogger(__name__).debug("benchmark_start")
    result = run_with_console(config, headless_run_runner(run_benchmark))
    if not result.trials or any(not trial.summary.succeeded for trial in result.trials):
        return 4
    point_qualification: list[bool] = []
    if getattr(result, "result_db", None) is not None:
        point_qualification = [
            bool(evidence.point_qualified)
            for evidence in iter_sweep_point_evidence(result.result_db, run_id=result.run_id)
        ]
    qualification_failed = (
        not all(point_qualification)
        if point_qualification
        else any(not trial.summary.sweep_qualified for trial in result.trials)
    )
    return 3 if qualification_failed else 0
