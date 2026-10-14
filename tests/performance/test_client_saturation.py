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


def test_request_rate_selects_production_open_loop_plan(tmp_path):
    from perf_benchmark.core.models import Run
    args = BENCH.argument_parser().parse_args(["--scenario", "full", "--request-rate", "100", "--concurrency", "8"])
    args.concurrency = args.concurrency[0]
    ctx = BENCH.context(tmp_path, Run(name="open-loop fixture"), args, "http://127.0.0.1:8000")
    plan, = ctx.binding("scheduler").plugin.trial_plans()
    assert plan.load_profile.mode == "single-turn-open-loop"
    assert plan.load_profile.target_request_rate == 100
    assert plan.resources.ready_capacity == plan.resources.max_pending_requests == 8
    ctx.payloads.close()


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
    assert records[0]["failed"] > 0
    assert records[0]["fatal"] is None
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
    assert len(records) == 15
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
    for ordinal in (0, 1, 10, 1000):
        session = BENCH.make_session(PayloadRef(0, 0), trial.id, 4, True,
                                     session_ordinal=ordinal)
        turns = tuple(_TurnPlan(**{field.name: getattr(turn, field.name)
                                  for field in fields(_TurnPlan)}) for turn in session.turns)
        production = _materialize_session(_SessionPlan(0, "source", turns), trial, ordinal, cycle=2)
        assert session.id == production.id
        assert [turn.id for turn in session.turns] == [turn.id for turn in production.turns]
        assert all(turn.session_id == session.id for turn in session.turns)
        assert session.id not in seen
        seen.add(session.id)
