import asyncio
import json
import os
from pathlib import Path

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
import pytest

pytest.importorskip("opentelemetry.sdk")
pytest.importorskip("prometheus_client")
pytest.importorskip("psutil")
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from perf_benchmark.app.config import load_config
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader
from perf_benchmark.pipeline.contracts.results import (
    AttemptResultRecord, MeasurementRecord, MetricPoint, MetricWindowResultRecord, GroupedMetricRecord,
    RunRecord, SessionResultRecord, TrialFactRecord, TrialResultRecord, TurnResultRecord,
)
from perf_benchmark.runtime.cancellation import CancellationToken

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("cancel_last", [False, True])
@pytest.mark.parametrize("trace_mode", ["benchmark", "observe", "debug"])
async def test_subprocess_exports_persisted_spans_and_live_metrics(tmp_path, tokenizer_path, cancel_last, trace_mode):
    headers, spans = [], []
    stack = os.getenv("PERF_BENCHMARK_OBSERVATION_STACK", "")
    second_started = asyncio.Event()
    release_second = asyncio.Event()
    cancellation = CancellationToken()

    async def complete(request):
        headers.append(request.headers.get("traceparent"))
        await request.read()
        if len(headers) == 1:
            return web.Response(status=503)
        if len(headers) == 3:
            second_started.set()
            await release_second.wait()
            if cancellation.is_cancelled():
                return web.Response(status=499)
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"first"}}]}\n\n')
        await asyncio.sleep(.01)
        await response.write(b'data: {"choices":[{"delta":{"content":"last"}}],"usage":{"prompt_tokens":21,"completion_tokens":2}}\n\n')
        await response.write(b"data: [DONE]\n\n")
        return response

    async def export(request):
        payload = await request.read()
        message = ExportTraceServiceRequest.FromString(payload)
        for resource in message.resource_spans:
            for scope in resource.scope_spans:
                spans.extend(scope.spans)
        if stack:
            async with ClientSession() as client:
                async with client.post("http://127.0.0.1:4318/v1/traces", data=payload,
                                       headers={"Content-Type": "application/x-protobuf"}) as response:
                    assert response.status == 200
        return web.Response(body=b"", content_type="application/x-protobuf")

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    app.router.add_post("/v1/traces", export)
    server = TestServer(app)
    await server.start_server()
    discovery = ROOT / "deploy/observation/targets" if stack == "1" else tmp_path / "targets"
    source = tmp_path / "source.jsonl"
    source.write_text("\n".join(json.dumps({
        "id": str(i), "question": " ".join(["SENSITIVE"] * 21),
        "chatgpt_answers": ["short answer"], "human_answers": [],
    }) for i in range(2)))
    config, base = load_config(ROOT / "examples/openqa-ollama.yaml")
    config["logging"] = {"level": "WARNING", "stream": "stderr"}
    stages = config["pipeline"]
    stages["selector"]["settings"]["limit"] = 2
    stages["loader"]["settings"]["data_files"] = [str(source)]
    stages["normalization"]["settings"]["tokenizer_path"] = str(tokenizer_path)
    stages["executor"]["settings"]["base_url"] = str(server.make_url("")).rstrip("/")
    stages["executor"]["settings"]["extra_headers"] = {"Authorization": "Bearer TOP_SECRET"}
    stages["scheduler"]["settings"] = {
        "max_concurrency": 1, "stop": {"session_count": 2}, "on_exhausted": "error",
        "retry": {"max_attempts": 2, "delay_s": .01},
    }
    path = tmp_path / "run.db"
    stages["saver"]["settings"]["path"] = str(path)
    config["observation"] = {
        "enabled": True, "trace_mode": trace_mode, "port": 0, "discovery_dir": str(discovery),
        "advertise_host": "host.docker.internal" if stack == "1" else "127.0.0.1",
        "sample_rate": 0 if trace_mode == "debug" else 1,
        "host": "0.0.0.0" if stack == "1" else "127.0.0.1",
        "otlp_endpoint": str(server.make_url("/v1/traces")),
    }
    task = asyncio.create_task(Coordinator().execute(config, base_dir=base, cancellation=cancellation))
    try:
        async with asyncio.timeout(20):
            while not second_started.is_set():
                if task.done():
                    await task
                await asyncio.sleep(.05)
            reader = await asyncio.to_thread(SQLiteResultReader, path)
            run_id = (await asyncio.to_thread(reader.read_updates)).updates[0].run_id
            target = next(group for file in discovery.glob("*.benchmark.json")
                          for group in json.loads(file.read_text()) if group["labels"]["benchmark_run_id"] == run_id)
            port = int(target["targets"][0].rsplit(":", 1)[1])
            async with ClientSession() as client:
                while True:
                    async with client.get(f"http://127.0.0.1:{port}/metrics") as response:
                        text = await response.text()
                    if 'perf_benchmark_e2e_seconds_count{' in text:
                        break
                    await asyncio.sleep(.1)
                if stack == "1":
                    while True:
                        async with client.get("http://127.0.0.1:9090/api/v1/query", params={
                            "query": f'perf_benchmark_e2e_seconds_count{{benchmark_run_id="{run_id}"}}',
                        }) as response:
                            samples = (await response.json())["data"]["result"]
                        if any(sample["metric"].get("scope") == "turn" for sample in samples):
                            break
                        await asyncio.sleep(.2)
            reader = await asyncio.to_thread(SQLiteResultReader, path)
            run_id = (await asyncio.to_thread(reader.read_updates)).updates[0].run_id
            assert isinstance(run_id, str)
            assert (await asyncio.to_thread(reader.trials, run_id))[0]["status"] == "running"
        if cancel_last:
            cancellation.cancel("observation cancellation E2E")
        else:
            release_second.set()
        run = await asyncio.wait_for(task, 25)
    finally:
        release_second.set()
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await server.close()
    assert run.status == ("cancelled" if cancel_last else "succeeded")
    cursor, changed = None, []
    while True:
        page = await asyncio.to_thread(reader.read_updates, cursor)
        changed.extend(page.updates)
        cursor = page.cursor
        if page.caught_up:
            break
    assert {type(change.record) for change in changed} == {
        RunRecord, TrialResultRecord, TrialFactRecord, SessionResultRecord, TurnResultRecord,
        AttemptResultRecord, MeasurementRecord, MetricWindowResultRecord, MetricPoint, GroupedMetricRecord,
    }
    assert all(change.run_id == run.id for change in changed)
    assert all(change.trial_id is not None for change in changed
               if isinstance(change.record, (AttemptResultRecord, TurnResultRecord, TrialFactRecord)))
    for change in changed:
        if isinstance(change.record, TurnResultRecord):
            with pytest.raises(TypeError):
                change.record.measurements["request"]["started_ns"] = 0
    attempts = await asyncio.to_thread(lambda: tuple(reader.iter_attempt_records(run.id)))
    assert len(attempts) == 3
    assert sum(row["status"] == "cancelled" for row in attempts) == int(cancel_last)
    if trace_mode == "benchmark":
        assert headers == [None, None, None] and spans == []
        assert all(row["measurements"]["trace_context"] is None for row in attempts)
        observation = await asyncio.to_thread(reader.measurements, run.id, scope="run", scope_id=run.id)
        assert observation["observation"]["clock"]["uncertainty_ns"] >= 0
        assert b"TOP_SECRET" not in path.read_bytes()
        return
    assert len(headers) == 3 and all(value and value.endswith("-01") for value in headers)
    assert sorted(headers) == sorted(
        "00-" + row["measurements"]["trace_context"]["trace_id"] + "-"
        + row["measurements"]["trace_context"]["span_id"] + "-01"
        for row in attempts
    )
    assert headers[0].split("-")[1] == headers[1].split("-")[1]
    assert headers[0].split("-")[2] != headers[1].split("-")[2]
    exported = {span.span_id.hex(): span for span in spans}
    outputs = [span for span in spans if span.name == "benchmark.output_events"]
    assert len(exported) == 7 + len(outputs)
    session_spans = [span for span in spans if span.name == "benchmark.session"]
    turn_spans = [span for span in spans if span.name == "benchmark.turn"]
    assert len(session_spans) == len(turn_spans) == 2
    session_ids = {span.span_id.hex() for span in session_spans}
    assert all(len(span.links) == 1 and span.links[0].span_id.hex() in session_ids for span in turn_spans)
    assert len(outputs) == ((1 if cancel_last else 2) if trace_mode == "debug" else 0)
    assert all(span.parent_span_id.hex() in exported for span in outputs)
    assert all(event.name == "output.event" for span in outputs for event in span.events)
    for attempt in attempts:
        measurement = attempt["measurements"]
        identity = measurement["trace_context"]
        span = exported[identity["span_id"]]
        attributes = {a.key: a.value for a in span.attributes}
        assert attributes["benchmark.request.model"].string_value == measurement["profile"]["model"]
        assert attributes["gen_ai.request.model"].string_value == measurement["profile"]["model"]
        assert attributes["benchmark.request.body_bytes"].int_value == measurement["profile"]["body_bytes"]
        assert attributes["benchmark.usage.cache_availability"].string_value == "unknown"
        assert span.trace_id.hex() == identity["trace_id"]
        assert span.parent_span_id.hex() == identity["parent_span_id"]
        assert identity["parent_span_id"] in exported
        assert measurement["result_ready_ns"] >= measurement["response_completed_ns"]
        assert attributes["benchmark.metric.e2e.value"].double_value == attempt["metrics"]["e2e"]["statistics"]["value"]
        assert span.end_time_unix_nano >= next(event.time_unix_nano for event in span.events if event.name == "response.complete")
        assert "result.ready" in {event.name for event in span.events}
    observation = await asyncio.to_thread(reader.measurements, run.id, scope="run", scope_id=run.id)
    coverage = observation["observation_summary"]
    assert coverage["availability"] == "observed"
    assert coverage["output_messages_sent"] == len(outputs) and coverage["output_messages_dropped"] == 0
    assert coverage["observer"]["complete"] is True
    assert coverage["observer"]["trace_exported_spans"] == len(spans)
    raw = b"".join(span.SerializeToString() for span in spans)
    assert b"SENSITIVE" not in raw and b"TOP_SECRET" not in raw
    assert b"TOP_SECRET" not in path.read_bytes()
    if stack:
        async with ClientSession() as client:
            for trace_id in {span.trace_id.hex() for span in spans}:
                async with client.get(f"http://127.0.0.1:3200/api/traces/{trace_id}") as response:
                    assert response.status == 200
                    payload = await response.read()
                    expected_names = {span.name for span in spans if span.trace_id.hex() == trace_id}
                    assert all(name.encode() in payload for name in expected_names)
        # Exercise the production ResultReader -> Tempo -> HTTP projection too.
        # OTLP acceptance alone cannot prove that output events are queryable.
        from perf_benchmark.app.results import create_app

        async with TestServer(create_app(tmp_path)) as results_server:
            async with ClientSession() as client:
                async with client.get(results_server.make_url(f"/api/runs/{run.id}/timeline")) as response:
                    assert response.status == 200
                    timeline = await response.json()
        assert len(timeline["outputs"]) == sum(len(span.events) for span in outputs)
        by_attempt = {(row["turn_id"], row["attempt"]): row for row in attempts}
        for row in timeline["coverage"]:
            fact = by_attempt[row["turn_id"], row["attempt"]]["measurements"]
            captured = [item for item in timeline["outputs"]
                        if (item["turn_id"], item["attempt"]) == (row["turn_id"], row["attempt"])]
            assert row["captured_outputs"] == len(captured)
            assert len(captured) == (fact["output_event_count"] if trace_mode == "debug" else 0)
            if captured:
                assert row["output_evidence"] == "可用"
                assert int(captured[0]["timestamp_ns"]) == fact["first_output_ns"]
                assert int(captured[-1]["timestamp_ns"]) == fact["last_output_ns"]
