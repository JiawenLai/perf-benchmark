from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from perf_benchmark.runtime.cancellation import CancellationToken


ROOT = Path(__file__).parents[2]
SPEC = importlib.util.spec_from_file_location(
    "client_saturation", ROOT / "benchmarks/client_saturation.py"
)
assert SPEC is not None and SPEC.loader is not None
BENCH = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = BENCH
SPEC.loader.exec_module(BENCH)

# Machine-dependent acceptance policy belongs here, not to the production CLI.
LOOP_LAG_P99_MAX_MS = 10.0
THROUGHPUT_MIN = 0.95
SERVER_WRITE_GROWTH_RATIO_MAX = 1.50
SERVER_WRITE_GROWTH_TOLERANCE_MS = 0.20


def invoke(*args, timeout=120):
    transport = os.getenv("PERF_BENCHMARK_TRANSPORT", "native-rust")
    if "--transport" not in args:
        args = (*args, "--transport", transport)
    completed = subprocess.run(
        [sys.executable, str(ROOT / "benchmarks/client_saturation.py"), *args, "--json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    records = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
    return completed, records


def test_raw_framer_counts_split_and_coalesced_records():
    stream = (
        BENCH.EMPTY_EVENT
        + b": ping\n\n"
        + BENCH.EVENT * 3
        + b'data: {"choices":[],"usage":{"completion_tokens":3}}\n\n'
        + b"data: [DONE]\n\n"
    )
    for width in (1, 7, len(stream)):
        framer = BENCH.RawFramer()
        count = sum(framer.feed(stream[i : i + width]) for i in range(0, len(stream), width))
        framer.finish(3)
        assert count == 3


def test_raw_framer_rejects_truncation_and_error():
    framer = BENCH.RawFramer()
    framer.feed(BENCH.EVENT)
    with pytest.raises(ValueError, match="incomplete"):
        framer.finish(1)
    with pytest.raises(RuntimeError, match="stream error"):
        framer.feed(b'data: {"error":{"message":"bad"}}\n\n')


def test_raw_framer_handles_complete_events_between_fragmented_records():
    framer = BENCH.RawFramer()
    assert framer.feed(BENCH.EMPTY_EVENT[:9]) == 0
    assert framer.feed(BENCH.EMPTY_EVENT[9:] + BENCH.EVENT[:7]) == 0
    assert framer.feed(BENCH.EVENT[7:]) == 1
    assert framer.feed(BENCH.EVENT) == 1
    assert framer.feed(BENCH.EVENT * 2) == 2
    assert framer.feed(b'data: {"usage":{"completion_tokens":4}}\n\n') == 0
    assert framer.feed(b'data: [DONE]\n\n') == 0
    assert framer.feed(BENCH.EVENT) == 0
    framer.finish(4)


def test_http_occupancy_uses_clipped_request_intervals():
    assert BENCH.overlap_ns(0, 30, 10, 20) == 10
    assert BENCH.overlap_ns(0, 15, 10, 20) == 5
    assert BENCH.overlap_ns(15, 30, 10, 20) == 5
    assert BENCH.overlap_ns(20, 30, 10, 20) == 0
    assert BENCH.overlap_ns(0, 9, 10, 20) == 0


def test_latency_cohort_uses_request_start_independently_of_throughput_window():
    result = BENCH.Result(start=100, end=200)

    def turn(started_ns, response_completed_ns):
        request = SimpleNamespace(
            started_ns=started_ns,
            first_output_ns=started_ns + 10,
            response_completed_ns=response_completed_ns,
            output_chars=len(BENCH.TEXT),
            output_event_count=1,
        )
        return SimpleNamespace(
            status="succeeded",
            usage={"prompt_tokens": 8, "completion_tokens": 1, "total_tokens": 9},
            measurements=SimpleNamespace(request=request),
        )

    result.turn(turn(150, 250), expected=1, streaming=True)
    assert result.requests == 0
    assert result.request_starts == 1
    assert result.ttft == [10 / 1e6]
    assert result.e2e == [100 / 1e6]

    result.turn(turn(50, 150), expected=1, streaming=True)
    assert result.requests == 1
    assert result.request_starts == 1
    assert result.ttft == [10 / 1e6]
    assert result.e2e == [100 / 1e6]


def test_tpot_uses_measured_output_boundaries_and_server_token_usage():
    result = BENCH.Result(start=100, end=200)
    request = SimpleNamespace(started_ns=110, first_output_ns=120, last_output_ns=180,
                              response_completed_ns=210, output_chars=4 * len(BENCH.TEXT), output_event_count=4)
    turn = SimpleNamespace(status="succeeded", usage={"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12},
                           measurements=SimpleNamespace(request=request))
    result.turn(turn, expected=4, streaming=True)
    assert result.tpot == [20 / 1e6]
    assert result.request_starts == 1
    result.turn(turn, expected=4, streaming=False)
    assert result.tpot == [20 / 1e6]


@pytest.mark.parametrize("end,wakes,lag,count,maximum,expected", [
    (130_000_000, [100_000_000, 115_000_000, 150_000_000], [5.0], 2, 5.0, 125_000_000),
    (110_000_000, [100_000_000, 150_000_000], [], 1, 0.0, 110_000_000),
])
async def test_loop_diagnostics_keep_cross_end_wake_without_changing_p99_cohort(
    monkeypatch, end, wakes, lag, count, maximum, expected,
):
    now = 100_000_000
    wake_times = iter(wakes)

    async def sleep(_delay):
        nonlocal now
        now = next(wake_times)

    monkeypatch.setattr(BENCH, "perf_counter_ns", lambda: now)
    monkeypatch.setattr(BENCH.asyncio, "sleep", sleep)
    result = BENCH.Result(start=100_000_000, end=end)
    await BENCH.monitor(result, {})

    assert result.lag == lag
    assert result.loop_lag_diagnostics["sample_count"] == count
    assert result.loop_lag_diagnostics["max_ms"] == maximum
    assert result.loop_lag_diagnostics["last_sample"] == {
        "expected_ns": expected,
        "observed_ns": 150_000_000,
        "measurement_lag_ms": (end - expected) / 1e6,
        "crossed_end": True,
        "after_end_ms": (150_000_000 - end) / 1e6,
    }


@pytest.mark.parametrize("profile", [False, True])
async def test_monitor_profile_covers_warmup_without_changing_measurement_cohorts(
    monkeypatch, profile,
):
    now = 0
    ticks, queue_samples = [], []

    async def sleep(delay):
        nonlocal now
        target = now + round(delay * 1e9)
        now = 70_000_000 if target == 20_000_000 else 150_000_000 if target == 140_000_000 else target

    def queue_size():
        queue_samples.append(now)
        return 3

    monkeypatch.setattr(BENCH, "perf_counter_ns", lambda: now)
    monkeypatch.setattr(BENCH, "process_time_ns", lambda: now * 2)
    monkeypatch.setattr(BENCH, "thread_time_ns", lambda: now * 3)
    monkeypatch.setattr(BENCH.asyncio, "sleep", sleep)
    probe = SimpleNamespace(loop_tick=lambda *tick: ticks.append(tick)) if profile else None
    result = BENCH.Result(start=100_000_000, end=140_000_000)
    await BENCH.monitor(result, {"metrics": queue_size}, probe)

    assert (result.cpu_start, result.cpu_end) == (200_000_000, 300_000_000)
    assert (result.loop_cpu_start, result.loop_cpu_end) == (300_000_000, 450_000_000)
    assert result.lag == [0, 0, 0]
    assert result.loop_lag_diagnostics["sample_count"] == 4
    assert result.loop_lag_diagnostics["max_ms"] == 0
    assert queue_samples == [110_000_000, 120_000_000, 130_000_000]
    assert result.peaks == {"metrics": 3}
    if profile:
        assert (20_000_000, 70_000_000, 210_000_000) in ticks
        assert ticks[-1] == (140_000_000, 150_000_000, 450_000_000)
    else:
        assert ticks == []


@pytest.mark.parametrize("profile", [False, True])
async def test_monitor_warmup_wake_crosses_start_without_reassigning_measurements(
    monkeypatch, profile,
):
    from benchmarks.execution_diagnostics import ExecutionProbe

    now = 85_000_000
    queue_samples = []

    async def sleep(delay):
        nonlocal now
        target = now + round(delay * 1e9)
        now = 110_000_000 if target in (95_000_000, 100_000_000) else 155_000_000 if target == 145_000_000 else target

    def queue_size():
        queue_samples.append(now)
        return 3

    monkeypatch.setattr(BENCH, "perf_counter_ns", lambda: now)
    monkeypatch.setattr(BENCH, "process_time_ns", lambda: now * 2)
    monkeypatch.setattr(BENCH, "thread_time_ns", lambda: now * 3)
    monkeypatch.setattr(BENCH.asyncio, "sleep", sleep)
    result = BENCH.Result(start=100_000_000, end=145_000_000)
    probe = ExecutionProbe(result) if profile else None
    await BENCH.monitor(result, {"metrics": queue_size}, probe)

    assert (result.cpu_start, result.cpu_end) == (220_000_000, 310_000_000)
    assert (result.loop_cpu_start, result.loop_cpu_end) == (330_000_000, 465_000_000)
    assert result.lag == [0, 0, 0]
    assert result.loop_lag_diagnostics["sample_count"] == 4
    assert result.loop_lag_diagnostics["max_ms"] == 0
    assert queue_samples == [120_000_000, 130_000_000, 140_000_000]
    assert result.peaks == {"metrics": 3}
    if probe is not None:
        assert probe.report()["runtime_timeline"]["loop_gaps"][0] == {
            "expected_ns": 95_000_000, "observed_ns": 110_000_000, "lag_ns": 15_000_000,
            "interval_start_ns": 85_000_000, "interval_wall_ns": 25_000_000,
            "interval_thread_cpu_ns": 75_000_000,
        }
        assert probe.report()["formal_result_claim"] is False


def test_attempt_scheduler_lag_phases_use_offered_minus_target_and_keep_boundaries():
    result = BENCH.Result(start=100_000_000, end=200_000_000)
    recorder = BENCH.Recorder(result, SimpleNamespace(), None)
    turn = SimpleNamespace(id="turn")

    def record(target, offered, started):
        request = SimpleNamespace(target_ns=target, offered_ns=offered, started_ns=started)
        recorder.record_attempt(turn, SimpleNamespace(attempt=1, request=request))

    record(95_000_000, 90_000_000, 97_000_000)
    assert result.scheduler_lag_phases["warmup"]["max_ms"] == -5.0
    record(90_000_000, 95_000_000, 99_000_000)
    record(99_000_000, 100_000_000, 105_000_000)
    record(189_000_000, 200_000_000, None)
    record(None, 110_000_000, 115_000_000)

    phases = result.scheduler_lag_phases
    assert {name: value["count"] for name, value in phases.items()} == {
        "warmup": 2, "measurement": 1, "drain": 1,
    }
    assert {name: value["max_ms"] for name, value in phases.items()} == {
        "warmup": 5.0, "measurement": 1.0, "drain": 11.0,
    }
    assert phases["measurement"]["max_sample"] == {
        "turn_id": "turn", "attempt": 1,
        "target_ns": 99_000_000, "offered_ns": 100_000_000, "started_ns": 105_000_000,
    }
    assert phases["drain"]["max_sample"]["started_ns"] is None


def test_request_rate_selects_production_open_loop_plan(tmp_path):
    from perf_benchmark.core.models import Run
    args = BENCH.argument_parser().parse_args(["--scenario", "full", "--request-rate", "100", "--concurrency", "8"])
    args.concurrency = args.concurrency[0]
    ctx = BENCH.context(tmp_path, Run(name="open-loop fixture"), args, "http://127.0.0.1:8000")
    plan, = ctx.binding("scheduler").plugin.trial_plans()
    assert plan.load_profile.mode == "turn-open-loop"
    assert plan.load_profile.target_request_rate == 100
    assert plan.resources.ready_capacity == plan.resources.max_pending_requests == 8
    ctx.payloads.close()


async def test_full_client_uses_scheduler_strategy_factory(monkeypatch):
    from perf_benchmark.plugins.scheduler.turn_open_loop import TurnOpenLoopScheduler

    strategies = []
    original = TurnOpenLoopScheduler.create_strategy

    def create_strategy(self, *args, **kwargs):
        strategy = original(self, *args, **kwargs)
        strategies.append(strategy)
        return strategy

    class EngineBoundary(Exception):
        pass

    def engine_boundary(*args, **kwargs):
        assert len(strategies) == 1
        assert args[5] is strategies[0]
        assert strategies[0].attempts.reuse_session_arrival
        assert strategies[0].attempts.clock is strategies[0].session_clock
        raise EngineBoundary

    monkeypatch.setattr(TurnOpenLoopScheduler, "create_strategy", create_strategy)
    monkeypatch.setattr(BENCH, "ExecutionEngine", engine_boundary)
    args = BENCH.argument_parser().parse_args(["--scenario", "full", "--request-rate", "1000", "--concurrency", "64"])
    args.concurrency = args.concurrency[0]
    with pytest.raises(EngineBoundary):
        await BENCH.client(args, "http://127.0.0.1:8000")


async def test_full_client_executes_admitted_session_after_measurement_end(monkeypatch):
    admitted, executed = object(), []

    class ControlBoundary(Exception):
        pass

    class Control:
        def __init__(self, *, connector):
            self.connector = connector

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            await self.connector.close()

        def get(self, *args):
            raise ControlBoundary

    async def ended_window():
        end = BENCH.perf_counter_ns() - 1_000_000
        return {"start": end - 10_000_000, "end": end}

    async def run_session(self, session, admission):
        executed.append(session)

    async def workload(execution, *args, **kwargs):
        await execution.runner.run(admitted, None)

    monkeypatch.setattr(BENCH.aiohttp, "ClientSession", Control)
    monkeypatch.setattr(BENCH.ExecutionEngine, "run", run_session)
    monkeypatch.setattr(BENCH, "run_workload", workload)
    args = BENCH.argument_parser().parse_args(["--scenario", "full", "--request-rate", "1000", "--concurrency", "1"])
    args.concurrency = args.concurrency[0]
    with pytest.raises(ControlBoundary):
        await BENCH.client(args, "http://127.0.0.1:8000", start_window=ended_window)
    assert executed == [admitted]


def test_fixture_payload_size_and_live_shape():
    for live in (False, True):
        value = BENCH.payload_bytes(4096, live)
        assert len(value) == 4096
        assert ("messages" in json.loads(value)) is not live


def test_reference_peer_isolates_otlp_and_closes_both_processes(tmp_path, monkeypatch):
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    monkeypatch.setenv("GORACE", "halt_on_error=1")
    binary = tmp_path / "fixture"
    subprocess.run(
        ["go", "build", "-mod=readonly", "-race", "-o", str(binary),
         str(ROOT / "benchmarks/client_saturation_server.go")],
        cwd=ROOT / "benchmarks", check=True, capture_output=True,
    )
    args = SimpleNamespace(
        fixture_binary=str(binary), observation=True, trace_mode="observe", trace_export=True, otlp_endpoint=None,
        correlate_requests=False, chunks=4, rate=40,
        framing="split", fault="none",
    )
    with BENCH.fixture_servers(args) as peers:
        server, sink = peers["inference"][0], peers["otlp"][0]
        assert peers["inference"][1] != peers["otlp"][1]
        body = json.dumps({"model": "benchmark", "messages": [{}], "stream": True}).encode()
        with urlopen(Request(server + "/v1/chat/completions", data=body), timeout=5) as response:
            framer = BENCH.RawFramer()
            assert framer.feed(response.read()) == 4
            framer.finish(4)
        with urlopen(Request(sink + "/v1/traces", data=b"protobuf fixture"), timeout=5) as response:
            assert response.status == 200
        with pytest.raises(HTTPError) as error:
            urlopen(Request(server + "/v1/traces", data=b"not an inference request"), timeout=5)
        with error.value:
            assert error.value.code == 404
        for name, (url, pid) in peers.items():
            with urlopen(url + "/control/stats", timeout=5) as response:
                stats = json.load(response)
            assert stats["pid"] == pid
            assert stats["mode"] == name
            assert stats["requests"] == 1
    for _, pid in peers.values():
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


async def test_cancel_fault_waits_for_an_in_flight_transport() -> None:
    result = BENCH.Result(end=BENCH.perf_counter_ns() + 1_000_000_000)
    cancellation = CancellationToken()
    waiting = asyncio.create_task(
        BENCH.cancel_when_transport_active(result, cancellation)
    )

    await asyncio.sleep(0)
    assert not waiting.done()
    assert not cancellation.is_cancelled()
    result.transport_outcomes["started"] = 1
    await asyncio.wait_for(waiting, 1)

    assert cancellation.reason == "benchmark cancellation"


def test_all_scenarios_use_real_components_and_exact_counts():
    completed, records = invoke(
        "--scenario",
        "all",
        "--concurrency",
        "2",
        "--repetitions",
        "1",
        "--warmup",
        "0.1",
        "--duration",
        "0.5",
        "--chunks",
        "4",
        "--rate",
        "40",
    )
    assert completed.returncode == 0, (completed.stderr, records)
    by_name = {r["scenario"]: r for r in records}
    assert set(by_name) == set(BENCH.SCENARIOS)
    for record in records:
        assert record["fatal"] is None
        assert record["succeeded"] > 0
        assert record["failed"] == record["cancelled"] == record["accuracy_errors"] == 0
        assert record["request_errors"] == {}
        assert record["output_chars"] == int(round(record["events_s"] * 0.5)) * len(BENCH.TEXT)
        if record["scenario"] in ("raw", "native"):
            assert record["request_preparation"] == "trial-fixture"
            if record["scenario"] == "raw":
                assert record["network_reads_s"] > 0
            else:
                assert record["network_reads_s"] is None
                assert record["formal_result_claim"] is False
        else:
            assert record["request_preparation"] == "per-attempt"
            assert record["network_reads_s"] is None
        assert 0 <= record["average_in_flight"] <= 2
    assert by_name["full"]["scheduler_workers"] == 2
    assert {"metrics", "saver"} <= by_name["full"]["queue_peaks"].keys()
    assert by_name["full"]["committed_turns_after_run"] == by_name["full"]["succeeded"]
    assert by_name["full"]["trial_validity"]["execution_status"] == "succeeded"
    assert by_name["multi"]["server"]["live_requests"] > 0


@pytest.mark.parametrize(
    "extra",
    [
        ("--framing", "split"),
        ("--framing", "coalesced"),
        ("--non-stream",),
        ("--payload-bytes", "1048576"),
    ],
)
@pytest.mark.parametrize("scenario", ["single", "raw", "native"])
def test_protocol_and_large_body_smoke(extra, scenario):
    completed, records = invoke(
        "--scenario",
        scenario,
        "--concurrency",
        "1",
        "--repetitions",
        "1",
        "--warmup",
        "0.1",
        "--duration",
        "0.3",
        "--chunks",
        "4",
        "--rate",
        "40",
        *extra,
    )
    assert completed.returncode == 0, (completed.stderr, records)
    assert records[0]["succeeded"] > 0
    assert records[0]["accuracy_errors"] == 0


@pytest.mark.parametrize("fault", ["http", "disconnect", "stream"])
def test_full_pipeline_failures_are_visible_and_preserve_committed_results(fault):
    completed, records = invoke(
        "--scenario",
        "full",
        "--concurrency",
        "1",
        "--repetitions",
        "1",
        "--warmup",
        "0.05",
        "--duration",
        "0.4",
        "--chunks",
        "4",
        "--rate",
        "40",
        "--fault",
        fault,
    )
    assert completed.returncode == 1, completed.stderr
    assert len(records) == 1, (completed.stderr, records)
    assert {"fatal", "failed", "committed_turns_after_run"} <= records[0].keys(), (completed.stderr, records)
    assert records[0]["fatal"] is None, (completed.stderr, records)
    assert records[0]["failed"] > 0
    assert records[0]["committed_turns_after_run"] >= records[0]["failed"]


@pytest.mark.parametrize("transport", ["native-rust"])
def test_raw_and_full_use_identical_prepared_http_body(transport):
    process, records = invoke(
        "--scenario",
        "all",
        "--concurrency",
        "1",
        "--warmup",
        ".05",
        "--duration",
        ".2",
        "--chunks",
        "2",
        "--rate",
        "40",
        "--repetitions",
        "1",
        "--transport",
        transport,
    )
    assert process.returncode == 0, process.stderr
    by_name = {record["scenario"]: record for record in records}
    assert by_name["raw"]["first_body_sha256"] == by_name["full"]["first_body_sha256"]
    assert by_name["raw"]["request_body_bytes"] == by_name["full"]["request_body_bytes"]


@pytest.mark.parametrize("transport", ["native-rust"])
def test_cancellation_preserves_partial_results_and_releases_resources(transport):
    process, records = invoke(
        "--scenario",
        "full",
        "--concurrency",
        "2",
        "--warmup",
        ".1",
        "--duration",
        ".5",
        "--chunks",
        "4",
        "--rate",
        "40",
        "--repetitions",
        "1",
        "--fault",
        "cancel",
        "--transport",
        transport,
    )
    record = records[0]
    assert process.returncode == 1
    assert record["fatal"] is None
    assert record["cancelled"] > 0
    assert record["transport_outcomes"]["cancelled"] > 0
    assert record["transport_outcomes"]["unresolved"] == 0
    assert record["failed"] == 0
    assert record["succeeded"] > 0
    assert record["committed_turns_after_run"] == record["succeeded"] + record["cancelled"]
    assert not any(record["cleanup"].values())
    assert not any(record["writer_errors"].values())


@pytest.mark.parametrize(
    "extra",
    [
        ("--framing", "split"),
        ("--framing", "coalesced"),
        ("--non-stream",),
        ("--payload-bytes", str(1024 * 1024)),
        ("--fault", "http"),
        ("--fault", "disconnect"),
        ("--fault", "stream"),
    ],
)
def test_native_executor_uses_real_pipeline_and_fixture_semantics(extra):
    if shutil.which("go") is None:
        pytest.skip("Reference server requires the Go toolchain")
    process, records = invoke(
        "--scenario",
        "full",
        "--concurrency",
        "1",
        "--warmup",
        ".1",
        "--duration",
        ".4",
        "--chunks",
        "4",
        "--rate",
        "40",
        "--repetitions",
        "1",
        "--transport",
        "native-rust",
        *extra,
    )
    record = records[0]
    failed = "--fault" in extra
    assert process.returncode == int(failed)
    assert record["fatal"] is None
    assert record["accuracy_errors"] == 0
    assert record["scheduler_workers"] == 1
    assert record["committed_turns_after_run"] == record["succeeded"] + record["failed"]
    assert (record["failed"] > 0) == failed
    assert (record["transport_outcomes"]["failed"] > 0) == failed
    assert record["transport_outcomes"]["unresolved"] == 0
    assert not any(record["cleanup"].values())
    assert not any(record["writer_errors"].values())
    if not failed:
        assert record["output_chars"] > 0


@pytest.mark.performance_guardrail
@pytest.mark.skipif(
    os.getenv("PERF_BENCHMARK_PERFORMANCE_GUARDRAILS") != "1",
    reason="set PERF_BENCHMARK_PERFORMANCE_GUARDRAILS=1",
)
def test_client_does_not_pollute_server_measurements():
    concurrency = int(os.getenv("PERF_BENCHMARK_GUARDRAIL_CONCURRENCY", "1000"))
    warmup = float(os.getenv("PERF_BENCHMARK_GUARDRAIL_WARMUP", "5"))
    duration = float(os.getenv("PERF_BENCHMARK_GUARDRAIL_DURATION", "20"))
    chunks = int(os.getenv("PERF_BENCHMARK_GUARDRAIL_CHUNKS", "64"))
    rate = float(os.getenv("PERF_BENCHMARK_GUARDRAIL_RATE", "20"))
    completed, records = invoke(
        "--scenario",
        "all",
        "--concurrency",
        str(concurrency),
        "--warmup",
        str(warmup),
        "--duration",
        str(duration),
        "--chunks",
        str(chunks),
        "--rate",
        str(rate),
        "--repetitions",
        "3",
        timeout=15 * (warmup + duration + 2 * chunks / rate + 60),
    )
    print(json.dumps(records, indent=2))
    assert completed.returncode == 0, (completed.stderr[-4000:], records)
    assert len(records) == len(BENCH.SCENARIOS) * 3
    for repetition in range(1, 4):
        results = {r["scenario"]: r for r in records if r["repetition"] == repetition}
        assert set(results) == set(BENCH.SCENARIOS)
        assert results["raw"]["target_pct"] >= THROUGHPUT_MIN, "source/environment below target"
        for name, result in results.items():
            assert result["fatal"] is None, (name, result)
            assert not any(
                result[k] for k in ("failed", "cancelled", "accuracy_errors")
            ), name
            assert result["loop_lag_p99_ms"] is not None
            assert result["loop_lag_p99_ms"] <= LOOP_LAG_P99_MAX_MS, name
            assert not any(result["cleanup"].values()), name
            if result["transport"] == "native-rust":
                measured = result["execution_process_measurement"]
                assert measured["cpu_seconds"]["client"] > 0, name
                assert result["client_cpu_seconds"] == measured["cpu_seconds"]["client"], name
            if name == "full":
                assert not any(result["writer_errors"].values()), name
            assert result["average_in_flight"] >= concurrency * THROUGHPUT_MIN, name
            counts, totals = result["server"]["write_count"], result["server"]["write_ms"]
            assert min(counts) > 0, name
            early, late = totals[0] / counts[0], totals[1] / counts[1]
            assert (
                late <= early * SERVER_WRITE_GROWTH_RATIO_MAX + SERVER_WRITE_GROWTH_TOLERANCE_MS
            ), name
        assert results["full"]["scheduler_workers"] == concurrency
        assert results["full"]["committed_turns_during_run"] > 0
        assert results["full"]["events_s"] >= results["raw"]["events_s"] * THROUGHPUT_MIN
        assert results["hook"]["events_s"] >= results["single"]["events_s"] * THROUGHPUT_MIN


@pytest.mark.parametrize("transport", ["native-rust"])
@pytest.mark.parametrize("fault", ["metrics-overload", "saver-overload"])
def test_writer_overload_releases_bodies_and_preserves_committed_sqlite(transport, fault):
    completed, records = invoke(
        "--scenario",
        "full",
        "--transport",
        transport,
        "--concurrency",
        "4",
        "--warmup",
        ".1",
        "--duration",
        ".6",
        "--chunks",
        "4",
        "--rate",
        "40",
        "--repetitions",
        "1",
        "--fault",
        fault,
    )
    assert completed.returncode == 1, completed.stderr
    assert len(records) == 1, (
        f"benchmark returned {len(records)} records; "
        f"stdout={completed.stdout!r}; stderr={completed.stderr!r}"
    )
    record = records[0]
    assert "BatchWriterOverloaded" in record["fatal"]
    assert record["committed_turns_after_run"] > 0
    assert record["transport_outcomes"]["unresolved"] == 0
    assert not any(value for key, value in record["cleanup"].items() if key != "errors")
    assert not any("BufferError" in error for error in record["cleanup"]["errors"])
    assert record["accuracy_errors"] == 0

async def test_raw_observation_releases_response_without_cycle_collection():
    import gc
    import weakref
    from benchmarks.raw_http import HttpTransport
    from perf_benchmark.runtime.http.request import PreparedBody

    async def serve(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        await reader.readexactly(2)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    transport = HttpTransport(5)
    await transport.prepare()
    enabled = gc.isenabled()
    gc.disable()
    try:
        async def request():
            response = transport.request(
                f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/",
                body=PreparedBody((b"{}",), 2), headers={},
            )
            reference = weakref.ref(response)
            result = BENCH.Result(end=BENCH.perf_counter_ns() + 1_000_000_000)
            async with BENCH.ObservedRequest(response, result) as observed:
                assert observed.status == 200
                assert await observed.content.readany() == b"ok"
            assert result.transport_outcomes["succeeded"] == 1
            return reference

        reference = await request()
        assert reference() is None, "completed raw response requires cyclic GC"
    finally:
        if enabled:
            gc.enable()
        await transport.close()
        server.close()
        await server.wait_closed()

async def test_raw_upload_leaves_body_release_to_request_owner():
    from benchmarks.raw_http import _PreparedJsonPayload
    from perf_benchmark.runtime.http.request import PreparedBody

    # An async writer may still own queued buffers when write() returns.
    class Writer:
        def __init__(self):
            self.pending = []

        async def write(self, segment):
            self.pending.append(segment)

    view = memoryview(b"request body")
    body = PreparedBody((view,), len(view))
    writer = Writer()
    try:
        await _PreparedJsonPayload(body).write(writer)
        assert b"".join(writer.pending) == b"request body"
    finally:
        body.release()


def test_raw_failure_records_error_type_without_response_content():
    completed, records = invoke(
        "--scenario", "raw", "--concurrency", "1", "--repetitions", "1",
        "--warmup", "0.05", "--duration", "0.3", "--chunks", "4",
        "--rate", "40", "--fault", "disconnect",
    )
    assert completed.returncode == 1
    assert records[0]["request_errors"] == {"ClientPayloadError": 1}
    assert records[0]["failed"] == 1
    assert not any(records[0]["cleanup"].values())


def test_prepared_identity_matches_production_materialization():
    from perf_benchmark.core.models import Trial
    from perf_benchmark.pipeline.preparation.payloads import PayloadRef
    from perf_benchmark.pipeline.preparation.streaming import (
        _SessionPlan, _TurnPlan, _materialize_session,
    )
    from dataclasses import fields

    trial = Trial(id="run:trial-1")
    seen = set()
    plan_fields = {field.name for field in fields(_TurnPlan)}
    for ordinal in (0, 1, 10, 1000):
        session = BENCH.make_session(PayloadRef(0, 0), trial.id, 4, True,
                                     session_ordinal=ordinal)
        turns = tuple(_TurnPlan(**{field.name: getattr(turn, field.name)
                                  for field in fields(turn) if field.name in plan_fields})
                      for turn in session.turns)
        production = _materialize_session(_SessionPlan(0, "source", turns), trial, ordinal, cycle=2)
        assert session.id == production.id
        assert [turn.id for turn in session.turns] == [turn.id for turn in production.turns]
        assert all(turn.session_id == session.id for turn in session.turns)
        assert session.id not in seen
        seen.add(session.id)


def test_isolated_client_retains_startup_connection_failure(monkeypatch):
    from benchmarks import startup_connection_probe as startup

    original = OSError(49, "Can't assign requested address")
    requests = []
    records, closed = [], []
    snapshot = {"process_fd_count": 11, "system_tcp_states": {"TIME_WAIT": 3}}
    monkeypatch.setattr(startup, "error_snapshot", lambda sockets: snapshot)

    class FailedRequest:
        async def __aenter__(self):
            raise original

        async def __aexit__(self, *args):
            return False

    class Control:
        def post(self, url, **kwargs):
            requests.append((url, kwargs))
            return FailedRequest()

    async def failed_client(args, url):
        await startup.request_start_window(
            Control(), url, warmup=1, duration=60, sockets=[],
        )

    monkeypatch.setattr(BENCH, "client", failed_client)
    pipe = SimpleNamespace(send=records.append, close=lambda: closed.append(True))
    BENCH._client_entry(SimpleNamespace(cprofile=False), "http://127.0.0.1:12345", pipe)

    assert len(requests) == len(records) == 1
    assert records[0]["fatal"] == "OSError: [Errno 49] Can't assign requested address"
    evidence = records[0]["startup_connection"]
    assert evidence["original_errno"] == 49
    assert evidence["operation"] == "POST /control/start"
    assert evidence["snapshot"] == snapshot
    assert closed == [True]
