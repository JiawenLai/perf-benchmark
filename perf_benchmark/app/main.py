from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

import yaml

from perf_benchmark import __version__
from perf_benchmark.app.config import load_config
from perf_benchmark.core.errors import PipelineError
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.pipeline.dataset_cache import (
    DatasetCache,
    dataset_cache_settings,
)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="perf-benchmark")
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("config", type=Path)
    cache = commands.add_parser("cache")
    cache_commands = cache.add_subparsers(dest="cache_command", required=True)
    clear = cache_commands.add_parser("clear")
    clear.add_argument("--config", type=Path)
    return root


async def run_config(path: Path) -> int:
    config, base_dir = load_config(path)
    run = await Coordinator().execute(config, base_dir=base_dir)
    print(json.dumps({
        "run_id": run.id,
        "status": run.status,
        "metrics": run.metrics,
        "artifacts": run.artifacts,
    }, ensure_ascii=False))
    return 0 if run.status == "succeeded" else 1


def console_main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "run":
            return asyncio.run(run_config(args.config))
        if args.command == "cache" and args.cache_command == "clear":
            if args.config is None:
                cache = DatasetCache()
            else:
                config, base_dir = load_config(args.config)
                settings = dataset_cache_settings(config, base_dir=base_dir)
                cache = DatasetCache(settings.root, max_bytes=settings.max_bytes)
            print(json.dumps(cache.clear().as_dict(), ensure_ascii=False))
            return 0
    except (OSError, TypeError, ValueError, PipelineError, yaml.YAMLError) as exc:
        print(f"perf-benchmark: {exc}", file=sys.stderr)
        return 2
    return 2
