"""CLI adapter for the TUI Host. Parent wires add_tui_parser into runtime.py."""

from __future__ import annotations

import argparse
import sys

from perf_benchmark.cli.errors import CliInputError
from perf_benchmark.tui import BenchTui, LaunchOptions


def add_tui_parser(subparsers) -> argparse.ArgumentParser:
    parser = subparsers.add_parser(
        "tui",
        help="interactive TUI Host for one Benchmark Definition",
    )
    parser.add_argument("--config", help="Benchmark Definition YAML (.yaml or .yml)")
    parser.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="PATH=VALUE",
        help="overlay dotted path (repeatable)",
    )
    return parser


def run_tui(args) -> int:
    if not _has_tty():
        raise CliInputError("tui requires a TTY; it does not fall back to headless run")
    launch = LaunchOptions(
        config=getattr(args, "config", None),
        sets=tuple(args.set or ()),
        direct_tokens=tuple(getattr(args, "direct_cli_tokens", ()) or ()),
    )
    BenchTui(launch=launch).run()
    return 0


def _has_tty() -> bool:
    stdin_tty = getattr(sys.stdin, "isatty", lambda: False)
    stdout_tty = getattr(sys.stdout, "isatty", lambda: False)
    return bool(stdin_tty() and stdout_tty())
