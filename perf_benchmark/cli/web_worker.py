"""Subprocess entrypoint for one Web-created Run."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

from perf_benchmark.application import run_benchmark
from perf_benchmark.benchmark_definition import BenchmarkDefinition, compile_mapping
from perf_benchmark.config.loader import resolve_definition_paths
from perf_benchmark.protocols.api_keys import load_api_keys


def _write_status(path: Path, value: dict[str, object]) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


async def _execute(config_path: Path, status_path: Path, run_id: str) -> int:
    raw_config = json.loads(config_path.read_text(encoding="utf-8"))
    resolve_definition_paths(raw_config, base_dir=config_path.parent)
    definition = BenchmarkDefinition.model_validate(raw_config)
    config = compile_mapping(definition.model_dump(mode="python"))
    _write_status(status_path, {"run_id": run_id, "state": "running"})
    try:
        result = await run_benchmark(config, run_id=run_id)
    except BaseException as error:
        _write_status(
            status_path,
            {
                "run_id": run_id,
                "state": "failed",
                "error": _redacted_worker_error(error),
                "error_type": type(error).__name__,
            },
        )
        return 1
    _write_status(
        status_path,
        {
            "run_id": result.run_id,
            "state": "completed",
            "database": str(result.result_db),
            "trial_ids": [trial.trial_id for trial in result.trials],
        },
    )
    return 0


def _redacted_worker_error(error: BaseException) -> str:
    message = str(error)
    values: list[str] = []
    try:
        values.extend(load_api_keys())
    except ValueError:
        for name in ("PERF_TARGET_API_KEY", "PERF_TARGET_API_KEYS"):
            raw = os.environ.get(name)
            if raw:
                values.extend(item.strip() for item in raw.split(","))
    for value in filter(None, values):
        message = message.replace(value, "[redacted]")
    return message


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--status", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    return asyncio.run(_execute(args.config, args.status, args.run_id))


if __name__ == "__main__":
    raise SystemExit(main())
