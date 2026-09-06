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
    transport = os.getenv("PERF_BENCHMARK_TRANSPORT", "native-go")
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
    assert result.ttft == [10 / 1e6]
    assert result.e2e == [100 / 1e6]

    result.turn(turn(50, 150), expected=1, streaming=True)
    assert result.requests == 1
    assert result.ttft == [10 / 1e6]
    assert result.e2e == [100 / 1e6]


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
        cwd=ROOT / "perf_benchmark", check=True, capture_output=True,
    )
    args = SimpleNamespace(
        fixture_binary=str(binary), observation=True, chunks=4, rate=40,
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
        assert record["output_chars"] == int(round(record["events_s"] * 0.5)) * len(BENCH.TEXT)
        if record["scenario"] == "raw":
            assert record["network_reads_s"] > 0
        else:
            assert record["network_reads_s"] is None
        assert 0 <= record["average_in_flight"] <= 2
    assert by_name["full"]["scheduler_workers"] == 2
    assert {"metrics", "saver"} <= by_name["full"]["queue_peaks"].keys()
    assert by_name["full"]["committed_turns_after_run"] == by_name["full"]["succeeded"]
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
def test_protocol_and_large_body_smoke(extra):
    completed, records = invoke(
        "--scenario",
        "single",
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
    assert records[0]["failed"] > 0
    assert records[0]["fatal"] is None
    assert records[0]["committed_turns_after_run"] >= records[0]["failed"]


@pytest.mark.parametrize("transport", ["native-go", "go"])
def test_raw_and_full_use_identical_prepared_http_body(transport):
    if transport == "go" and shutil.which("go") is None:
        pytest.skip("Go comparison requires the Go toolchain")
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


@pytest.mark.parametrize("transport", ["native-go", "go"])
def test_cancellation_preserves_partial_results_and_releases_resources(transport):
    if transport == "go" and shutil.which("go") is None:
        pytest.skip("Go comparison requires the Go toolchain")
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
    if transport == "go":
        assert record["go"]["pending_after_cleanup"] == 0
        assert record["go"]["exit_code"] == 0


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
def test_go_comparison_uses_real_pipeline_and_fixture_semantics(extra):
    if shutil.which("go") is None:
        pytest.skip("Go comparison requires the Go toolchain")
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
        "go",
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
    assert record["go"]["pending_after_cleanup"] == 0
    assert record["go"]["exit_code"] == 0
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
    assert len(records) == 15
    for repetition in range(1, 4):
        results = {r["scenario"]: r for r in records if r["repetition"] == repetition}
        assert set(results) == set(BENCH.SCENARIOS)
        assert results["raw"]["target_pct"] >= THROUGHPUT_MIN, "source/environment below target"
        for name, result in results.items():
            assert result["fatal"] is None, (name, result)
            assert not any(
                result[k] for k in ("failed", "cancelled", "accuracy_errors", "decoder_overloads")
            ), name
            assert result["loop_lag_p99_ms"] is not None
            assert result["loop_lag_p99_ms"] <= LOOP_LAG_P99_MAX_MS, name
            assert not any(result["cleanup"].values()), name
            if result["transport"] == "native-go":
                measured = result["execution_process_measurement"]
                assert measured["cpu_seconds"]["executor"] > 0, name
                assert result["host_and_executor_cpu_seconds"] > result["cpu_seconds"], name
            if result.get("go"):
                assert result["go"]["loop_lag_p99_ms"] <= LOOP_LAG_P99_MAX_MS, name
                assert result["go"]["pending_after_cleanup"] == 0, name
                assert result["go"]["exit_code"] == 0, name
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


@pytest.mark.parametrize("cancelled", [False, True])
async def test_go_receiver_counts_terminal_once_despite_repeated_cancellation(cancelled):
    import asyncio
    from types import SimpleNamespace
    from perf_benchmark.runtime.http import PreparedBody

    sent, cancelling = asyncio.Event(), asyncio.Event()
    commands = []

    class Input:
        def write(self, data):
            command = json.loads(data)
            commands.append(command)
            (cancelling if command["kind"] == "cancel" else sent).set()

        async def drain(self):
            pass

    result = BENCH.Result()
    driver = BENCH.GoDriver("unused", result)
    output = asyncio.StreamReader()
    driver.process = SimpleNamespace(stdin=Input(), stdout=output)
    driver.reader = asyncio.create_task(driver._read())
    prepared = SimpleNamespace(
        spec=SimpleNamespace(url="http://unused", headers={}), body=PreparedBody((b"{}",), 2)
    )
    request = asyncio.create_task(driver.execute(prepared, True, False))
    await asyncio.wait_for(sent.wait(), 1)
    request.cancel()
    await asyncio.wait_for(cancelling.wait(), 1)
    request.cancel()
    await asyncio.sleep(0)
    reply = {
        "id": commands[0]["id"],
        "cancelled": cancelled,
        "error": "context canceled" if cancelled else "",
        "duration_ns": 1,
        "http_ns": 1,
        "reads": 1,
        "bytes": 10,
        "window_events": 1,
        "window_chars": 2,
    }
    output.feed_data(json.dumps(reply).encode() + b"\n")
    value = await asyncio.wait_for(request, 1)
    output.feed_eof()
    await driver.reader
    assert value["cancel_requested"]
    assert value["cancelled"] is cancelled
    assert result.transport_outcomes["started"] == 1
    assert result.transport_outcomes["cancelled"] == int(cancelled)
    assert result.transport_outcomes["succeeded"] == int(not cancelled)
    assert result.transport_outcomes["failed"] == 0
    assert result.events == 1
    assert not driver.pending
    assert not driver.requests
    assert driver.error is None


@pytest.fixture(scope="module")
def cleanup_go_binary(tmp_path_factory):
    if shutil.which("go") is None:
        pytest.skip("Go comparison requires the Go toolchain")
    binary = tmp_path_factory.mktemp("cleanup-go") / "worker"
    subprocess.run(
        ["go", "build", "-o", str(binary), str(ROOT / "benchmarks/client_saturation_go.go")],
        check=True,
        capture_output=True,
    )
    return str(binary)


@pytest.mark.parametrize("kill", [False, True])
async def test_go_child_exit_resolves_all_pending_requests(cleanup_go_binary, kill):
    import asyncio
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    entered, release = asyncio.Event(), asyncio.Event()

    async def complete(request):
        await request.read()
        entered.set()
        await release.wait()
        return web.Response(text="unused")

    app = web.Application()
    app.router.add_post("/", complete)
    server = TestServer(app)
    await server.start_server()
    result = BENCH.Result()
    driver = BENCH.GoDriver(cleanup_go_binary, result)
    try:
        await driver.open()
        _, pending = driver.send(
            "request", url=str(server.make_url("/")), body={}, headers={}, stream=True
        )
        await asyncio.wait_for(entered.wait(), 2)
        if kill:
            driver.process.kill()
            with pytest.raises(RuntimeError, match="pending"):
                await asyncio.wait_for(pending, 2)
            with pytest.raises(RuntimeError, match="pending"):
                await driver.close()
            assert result.transport_outcomes["failed"] == 1
        else:
            await driver.close()
            assert (await pending)["cancelled"]
            assert result.transport_outcomes["cancelled"] == 1
            assert driver.process.returncode == 0
        assert result.transport_outcomes["started"] == 1
        assert not driver.pending
        assert not driver.requests
    finally:
        release.set()
        if driver.process is not None and driver.process.returncode is None:
            driver.process.kill()
            await driver.process.wait()
        await server.close()


@pytest.mark.parametrize("transport", ["native-go", "go"])
@pytest.mark.parametrize("fault", ["metrics-overload", "saver-overload"])
def test_writer_overload_releases_bodies_and_preserves_committed_sqlite(transport, fault):
    if transport == "go" and shutil.which("go") is None:
        pytest.skip("Go comparison requires the Go toolchain")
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
    if transport == "go":
        assert record["go"]["pending_after_cleanup"] == 0
        assert record["go"]["exit_code"] == 0
