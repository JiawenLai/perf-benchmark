from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from perf_benchmark.application import run_benchmark
from perf_benchmark.config import load_effective_config
from perf_benchmark.results.export_cli import add_export_arguments, run_export

_RUN_COMMAND = "run"
_EXPORT_COMMAND = "export"
_PLAN_COMMANDS = {_RUN_COMMAND, _EXPORT_COMMAND}


def run_plan(args) -> int:
    return asyncio.run(_run_plan(Path(args.file), args.dry_run))


async def _run_plan(path: Path, dry_run: bool) -> int:
    value = json.loads(path.read_text(encoding="utf-8"))
    jobs = value.get("jobs") if isinstance(value, dict) else None
    if not isinstance(jobs, list) or not jobs:
        raise ValueError("run plan must contain a non-empty jobs list")
    export_parser = argparse.ArgumentParser(prog="perf-benchmark export")
    add_export_arguments(export_parser)
    completed = []
    for index, job in enumerate(jobs):
        if not isinstance(job, dict) or job.get("command") not in _PLAN_COMMANDS:
            raise ValueError(f"run plan job {index} must be a run or export object")
        if job["command"] == _RUN_COMMAND:
            config_path = Path(job["config"])
            if not config_path.is_absolute():
                config_path = path.parent / config_path
            config = load_effective_config(config_path, overrides=job.get("set", ()))
            if not dry_run:
                await run_benchmark(config)
        else:
            argv = job.get("argv")
            if not isinstance(argv, list) or not all(isinstance(item, str) for item in argv):
                raise ValueError(f"run plan export job {index} requires string argv")
            export_args = export_parser.parse_args(argv)
            if not dry_run:
                await asyncio.to_thread(run_export, export_args)
        completed.append({"index": index, "command": job["command"]})
    print(json.dumps({"dry_run": dry_run, "jobs": completed}))
    return 0
