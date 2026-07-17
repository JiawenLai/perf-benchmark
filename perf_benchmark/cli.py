from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence

from perf_benchmark.application import run_benchmark
from perf_benchmark.config import load_effective_config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="perf-benchmark")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("run", "validate"):
        child = subparsers.add_parser(command)
        child.add_argument("--config", required=True)
        child.add_argument("--set", action="append", default=[], metavar="PATH=VALUE")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = load_effective_config(args.config, overrides=args.set)
    if args.command == "validate":
        return 0
    asyncio.run(run_benchmark(config))
    return 0

