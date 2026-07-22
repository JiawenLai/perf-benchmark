from __future__ import annotations

import argparse
import asyncio
import base64
import json
import statistics
import sys
import time
import types
from dataclasses import dataclass
from pathlib import Path


def _load_legacy(root: Path):
    if not (root / "benchmark/runner/executor/benchmark.py").is_file():
        raise ValueError(f"not a legacy perf-benchmark tree: {root}")
    sys.path.insert(0, str(root))
    sys.modules["pybase64"] = base64
    for name, relative in (
        ("benchmark.runner", "benchmark/runner"),
        ("benchmark.runner.executor", "benchmark/runner/executor"),
        ("benchmark.data_loader", "benchmark/data_loader"),
        ("benchmark.request_func", "benchmark/request_func"),
    ):
        package = types.ModuleType(name)
        package.__path__ = [str(root / relative)]
        sys.modules[name] = package

    data_base = types.ModuleType("benchmark.data_loader.base")

    @dataclass
    class SampleRequest:
        prompt: object
        input_len: int | None = None
        output_len: int | None = None
        mm_content: dict | None = None
        replay_timestamp: float | None = None
        request_id: str | None = None
        user_id: str | None = None
        timestamp: float | None = None

    data_base.SampleRequest = SampleRequest
    sys.modules[data_base.__name__] = data_base
    from benchmark.request_func.base import RequestFuncOutput
    from benchmark.runner.executor.benchmark import ModelBenchmark
    import benchmark.runner.executor.benchmark as benchmark_module

    benchmark_module.MetricsReporter.report = staticmethod(lambda *_args, **_kwargs: None)
    return ModelBenchmark, RequestFuncOutput, SampleRequest


async def _measure(count: int, loaded) -> tuple[float, float]:
    model_benchmark, output_type, sample_type = loaded
    origin_ns = [0]
    dispatch_offsets_ns = []

    async def fake(request_func_input, session):
        dispatch_offsets_ns.append(time.perf_counter_ns() - origin_ns[0])
        await asyncio.sleep(0)
        return output_type(
            success=True,
            latency=2e-6,
            ttft=1e-6,
            prompt_len=1,
            completion_len=2,
            start_time=time.time(),
        )

    subject = model_benchmark("http://127.0.0.1", "fake", fake)
    requests = [sample_type("x", 1, 2) for _ in range(count)]
    origin_ns[0] = time.perf_counter_ns()
    cpu_start_ns = time.process_time_ns()
    await subject.benchmark(
        requests,
        float("inf"),
        open_pbar=False,
        max_concurrency=16,
    )
    cpu_us = (time.process_time_ns() - cpu_start_ns) / 1000 / count
    offsets_ms = sorted(value / 1e6 for value in dispatch_offsets_ns)
    return offsets_ms[int(0.95 * (count - 1))], cpu_us


async def _main(root: Path, counts: list[int], runs: int) -> None:
    loaded = _load_legacy(root.resolve())
    output = {
        "implementation": "legacy ModelBenchmark 0.3.2",
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "request_rate": "inf",
        "max_concurrency": 16,
        "runs": runs,
        "warmup_runs": 1,
        "workloads": {},
    }
    for count in counts:
        await _measure(count, loaded)
        samples = [await _measure(count, loaded) for _ in range(runs)]
        output["workloads"][str(count)] = {
            "p95_dispatch_ms_runs": [round(item[0], 6) for item in samples],
            "cpu_us_per_request_runs": [round(item[1], 3) for item in samples],
            "median_p95_dispatch_ms": round(statistics.median(x[0] for x in samples), 6),
            "median_cpu_us_per_request": round(statistics.median(x[1] for x in samples), 3),
        }
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--legacy-root", type=Path, required=True)
    parser.add_argument("--requests", type=int, nargs="+", default=[10, 100])
    parser.add_argument("--runs", type=int, default=9)
    arguments = parser.parse_args()
    if arguments.runs <= 0 or any(count <= 0 for count in arguments.requests):
        parser.error("runs and request counts must be positive")
    asyncio.run(_main(arguments.legacy_root, arguments.requests, arguments.runs))
