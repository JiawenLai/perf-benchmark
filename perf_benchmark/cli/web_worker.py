"""Subprocess entrypoint for one Web-created Run."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

from perf_benchmark.application.run.benchmark import run_benchmark
from perf_benchmark.config.benchmark_definition import BenchmarkDefinition, compile_mapping
from perf_benchmark.config.loader import resolve_definition_paths
from perf_benchmark.core.diagnostics import redacted_error


_RUNTIME_HEADERS_ENV = "PERF_RUN_EXTRA_HEADERS_JSON"


def _runtime_definition(config_path: Path) -> BenchmarkDefinition:
    envelope = json.loads(config_path.read_text(encoding="utf-8"))
    definition = envelope["definition"]
    resolve_definition_paths(definition, base_dir=config_path.parent)
    runtime_headers = json.loads(os.environ.get(_RUNTIME_HEADERS_ENV, "{}"))
    by_name = {item["name"]: item for item in definition["plugins"]}
    for name, headers in runtime_headers.items():
        if name not in by_name or not isinstance(headers, dict):
            raise ValueError(f"runtime headers reference unknown Plugin instance {name!r}")
        by_name[name]["config"]["extra_headers"] = headers
    return BenchmarkDefinition.model_validate(definition)


def _write_status(path: Path, value: dict[str, object]) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


async def _execute(config_path: Path, status_path: Path, run_id: str) -> int:
    definition = _runtime_definition(config_path)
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
                "error": redacted_error(error),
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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--status", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    return asyncio.run(_execute(args.config, args.status, args.run_id))


if __name__ == "__main__":
    raise SystemExit(main())
