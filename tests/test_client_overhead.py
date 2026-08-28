from __future__ import annotations

import asyncio
import cProfile
import json
import pstats
import statistics
import subprocess
import sys
import time
from pathlib import Path

import pytest

from perf_benchmark.core.models import (
    ChatInput,
    ExecutionSequence,
    Message,
    RequestTemplate,
    Turn,
    WorkloadView,
)
from perf_benchmark.plugins.host.catalog import PluginActivation
from perf_benchmark.core.runtime import RequestOutcome, RequestResult
from perf_benchmark.engine.policies.admission import AlwaysAdmit
from perf_benchmark.engine.support.events import EventPublisher
from perf_benchmark.engine.kernel.load_engine import LoadEngine
from perf_benchmark.engine.kernel.trial import (
    CapacityArrival,
    NotApplicablePolicy,
    ResolvedSchedulingPolicy,
    TrialInput,
    TrialLimits,
)

_BASELINE = json.loads(
    (Path(__file__).parent / "fixtures/client_overhead_baseline.json").read_text()
)
_MEASUREMENT_RUNS = 21


class _Feed:
    def __init__(self, count: int) -> None:
        self.units = [
            ExecutionSequence(
                sequence_id=str(index),
                workload_view=WorkloadView.REQUEST,
                request_projection_id=str(index),
                turns=(
                    Turn(
                        str(index),
                        0,
                        RequestTemplate(
                            str(index),
                            ChatInput((Message("user", "x"),)),
                            expected_input_tokens=1,
                            max_output_tokens=2,
                        ),
                    ),
                ),
                serialized_bytes=1,
            )
            for index in range(count)
        ]
        self.position = 0

    def fetch_units(self, max_units: int, max_bytes: int):
        units = self.units[self.position : self.position + max_units]
        self.position += len(units)
        return units

    async def fetch_units_async(self, max_units: int, max_bytes: int):
        return self.fetch_units(max_units, max_bytes)

    def exhausted(self) -> bool:
        return self.position >= len(self.units)


class _ImmediateClient:
    def __init__(self, origin_ns: list[int]) -> None:
        self.origin_ns = origin_ns
        self.dispatch_offsets_ns: list[int] = []

    async def execute(self, spec, observer):
        self.dispatch_offsets_ns.append(time.perf_counter_ns() - self.origin_ns[0])
        await asyncio.sleep(0)
        return RequestResult(
            spec,
            RequestOutcome.SUCCESS,
            scheduled_offset_ns=1,
            started_offset_ns=2,
            first_output_offset_ns=3,
            completed_offset_ns=4,
            prompt_tokens=1,
            completion_tokens=2,
        )


async def _measure_once(count: int) -> tuple[float, float]:
    origin_ns = [0]
    client = _ImmediateClient(origin_ns)
    engine = LoadEngine(client, EventPublisher(lambda event: None))
    feed = _Feed(count)
    max_units = max(256, count)
    unused = NotApplicablePolicy("test")
    trial = TrialInput(
        "run",
        "trial",
        feed,
        ResolvedSchedulingPolicy(
            (
                PluginActivation(
                    name="fixed-concurrency",
                    plugin="fixed-concurrency",
                    version="1",
                    scope="execution",
                    config={},
                    criticality="required",
                    provides=("workload-controller",),
                ),
            ),
            CapacityArrival(16),
            AlwaysAdmit(),
            unused,
            unused,
            unused,
            unused,
        ),
        None,
        60_000_000_000,
        TrialLimits(16, 0, max_units, 1024 * 1024, 0),
    )
    origin_ns[0] = time.perf_counter_ns()
    cpu_start_ns = time.process_time_ns()
    await engine.run_trial(trial)
    cpu_us_per_request = (time.process_time_ns() - cpu_start_ns) / 1000 / count
    offsets_ms = sorted(value / 1e6 for value in client.dispatch_offsets_ns)
    p95_dispatch_ms = offsets_ms[int(0.95 * (len(offsets_ms) - 1))]
    return p95_dispatch_ms, cpu_us_per_request


async def _measure_median(count: int) -> tuple[float, float]:
    await _measure_once(count)
    samples = [await _measure_once(count) for _ in range(_MEASUREMENT_RUNS)]
    return (
        statistics.median(item[0] for item in samples),
        statistics.median(item[1] for item in samples),
    )


@pytest.mark.asyncio
async def test_capacity_trial_stays_within_runtime_interface_call_budget() -> None:
    profiler = cProfile.Profile()
    profiler.enable()
    await _measure_once(100)
    profiler.disable()

    runtime_calls = sum(
        calls
        for (filename, _line, name), (calls, *_rest) in pstats.Stats(profiler).stats.items()
        if filename.endswith(("runtime_state.py", "runtime_types.py"))
    )

    assert runtime_calls <= 3_000


def _measure_in_isolated_process(count: int) -> tuple[float, float]:
    completed = subprocess.run(
        [sys.executable, str(Path(__file__)), str(count)],
        check=True,
        capture_output=True,
        text=True,
    )
    values = json.loads(completed.stdout)
    return values["p95_dispatch_ms"], values["cpu_us_per_request"]


@pytest.mark.parametrize("count", [10, 100])
def test_client_overhead_stays_within_legacy_baseline_budget(count: int) -> None:
    p95_dispatch_ms, cpu_us_per_request = _measure_in_isolated_process(count)
    budget = _BASELINE["workloads"][str(count)]

    assert p95_dispatch_ms <= budget["max_median_p95_dispatch_ms"], (
        f"median p95 dispatch {p95_dispatch_ms:.3f} ms exceeded "
        f"{budget['max_median_p95_dispatch_ms']:.3f} ms budget"
    )
    assert cpu_us_per_request <= budget["max_median_cpu_us_per_request"], (
        f"median CPU {cpu_us_per_request:.3f} us/request exceeded "
        f"{budget['max_median_cpu_us_per_request']:.3f} us/request budget"
    )


if __name__ == "__main__":
    measured_p95_ms, measured_cpu_us = asyncio.run(_measure_median(int(sys.argv[1])))
    print(
        json.dumps(
            {
                "p95_dispatch_ms": measured_p95_ms,
                "cpu_us_per_request": measured_cpu_us,
            }
        )
    )
