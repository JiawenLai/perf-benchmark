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
from opentelemetry.proto.trace.v1.trace_pb2 import Span, Status
from prometheus_client.parser import text_string_to_metric_families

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
    model = "qwen3.5:0.8b"
    stack = os.getenv("PERF_BENCHMARK_OBSERVATION_STACK", "")
    second_started = asyncio.Event()
    release_second = asyncio.Event()
    cancellation = CancellationToken()

    async def complete(request):
        headers.append(request.headers.get("traceparent"))
        await request.read()
        usage = {"prompt_tokens": 21, "completion_tokens": 2}
        if len(headers) == 1:
            return web.Response(status=503)
        if len(headers) == 2:
            usage["prompt_tokens_details"] = {"cached_tokens": 6}
        if len(headers) == 3:
            second_started.set()
            await release_second.wait()
            if cancellation.is_cancelled():
                return web.Response(status=499)
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"PRIVATE_OUTPUT"}}]}\n\n')
        await asyncio.sleep(.01)
        payload = json.dumps({"choices": [{"delta": {"content": "last"}}], "usage": usage})
        await response.write(f"data: {payload}\n\n".encode())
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
    stages["executor"]["settings"]["model"] = model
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
        "gen_ai_provider": "ollama",
        "gen_ai_token_metrics": True,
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
                token_totals = {
                    "gen_ai_client_inference_usage_input_tokens_total": 21,
                    "gen_ai_client_inference_usage_output_tokens_total": 2,
                    "gen_ai_client_inference_usage_cache_read_input_tokens_total": 6,
                }
                while True:
                    async with client.get(f"http://127.0.0.1:{port}/metrics") as response:
                        text = await response.text()
                    token_samples = [sample for family in text_string_to_metric_families(text)
                                     for sample in family.samples if sample.name in token_totals]
                    if ("perf_benchmark_e2e_seconds_count{" in text
                            and {sample.name for sample in token_samples} == token_totals.keys()):
                        break
                    await asyncio.sleep(.1)
                assert len(token_samples) == len(token_totals)
                assert {sample.name: sample.value for sample in token_samples} == token_totals
                assert all(sample.labels == {
                    "gen_ai_operation_name": "chat",
                    "gen_ai_provider_name": "ollama",
                    "gen_ai_request_model": model,
                    "gen_ai_token_modality": "unknown",
                } for sample in token_samples)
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
    failed, = (row for row in attempts if row["status"] == "failed")
    retried, = (row for row in attempts if row["turn_id"] == failed["turn_id"] and row["attempt"] == 2)
    assert failed["attempt"] == 1 and retried["status"] == "succeeded"
    assert (failed["measurements"]["http_status"], retried["measurements"]["http_status"]) == (503, 200)
    assert {key: retried["usage"].get(key) for key in ("prompt_tokens", "completion_tokens", "cached_tokens")} == {
        "prompt_tokens": 21, "completion_tokens": 2, "cached_tokens": 6,
    }
    assert retried["metrics"]["e2e"]["statistics"]["value"] > 0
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
    turn_spans = [span for span in spans if span.name == f"chat {model}"]
    assert len(session_spans) == len(turn_spans) == 2
    sessions = {span.span_id: span for span in session_spans}
    for span in turn_spans:
        attributes = {a.key: a.value for a in span.attributes}
        link, = span.links
        linked_session = sessions[link.span_id]
        session_attributes = {a.key: a.value for a in linked_session.attributes}
        assert link.trace_id == linked_session.trace_id
        assert attributes["benchmark.session_id"] == session_attributes["benchmark.session_id"]
        assert span.kind == Span.SPAN_KIND_CLIENT
        assert not span.parent_span_id
        assert attributes["gen_ai.operation.name"].string_value == "chat"
        assert attributes["gen_ai.provider.name"].string_value == "ollama"
        assert attributes["gen_ai.request.model"].string_value == model
        assert attributes["gen_ai.request.stream"].bool_value is True
        assert attributes["benchmark.request.stream"].bool_value is True
    assert len(outputs) == ((1 if cancel_last else 2) if trace_mode == "debug" else 0)
    assert all(span.parent_span_id.hex() in exported for span in outputs)
    assert all(event.name == "output.event" for span in outputs for event in span.events)
    for attempt in attempts:
        measurement = attempt["measurements"]
        identity = measurement["trace_context"]
        span = exported[identity["span_id"]]
        attributes = {a.key: a.value for a in span.attributes}
        assert span.name == "benchmark.attempt" and span.kind == Span.SPAN_KIND_CLIENT
        assert attributes["benchmark.request.model"].string_value == measurement["profile"]["model"]
        assert attributes["gen_ai.request.model"].string_value == measurement["profile"]["model"]
        assert attributes["benchmark.request.body_bytes"].int_value == measurement["profile"]["body_bytes"]
        if measurement["http_status"] is None:
            assert "http.response.status_code" not in attributes
        else:
            assert attributes["http.response.status_code"].int_value == measurement["http_status"]
        cache_availability = "reported" if attempt == retried else "unknown"
        assert attributes["benchmark.usage.cache_availability"].string_value == cache_availability
        assert span.trace_id.hex() == identity["trace_id"]
        assert span.parent_span_id.hex() == identity["parent_span_id"]
        assert identity["parent_span_id"] in exported
        assert measurement["result_ready_ns"] >= measurement["response_completed_ns"]
        assert attributes["benchmark.metric.e2e.value"].double_value == attempt["metrics"]["e2e"]["statistics"]["value"]
        assert span.end_time_unix_nano >= next(event.time_unix_nano for event in span.events if event.name == "response.complete")
        assert "result.ready" in {event.name for event in span.events}
    failed_identity = failed["measurements"]["trace_context"]
    retried_identity = retried["measurements"]["trace_context"]
    logical = exported[retried_identity["parent_span_id"]]
    assert logical in turn_spans
    assert logical.span_id.hex() == failed_identity["parent_span_id"]
    assert logical.trace_id.hex() == failed_identity["trace_id"] == retried_identity["trace_id"]
    failed_span, retried_span = exported[failed_identity["span_id"]], exported[retried_identity["span_id"]]
    assert failed_span.status.code == Status.STATUS_CODE_ERROR
    assert logical.status.code != Status.STATUS_CODE_ERROR
    assert logical.start_time_unix_nano <= failed_span.start_time_unix_nano < retried_span.start_time_unix_nano
    events = {event.name: event.time_unix_nano for event in retried_span.events}
    assert logical.end_time_unix_nano == events["response.complete"] < events["result.ready"]
    reported_usage = {"gen_ai.usage.input_tokens": 21, "gen_ai.usage.output_tokens": 2,
                      "gen_ai.usage.cache_read.input_tokens": 6}
    assert reported_usage.keys().isdisjoint(a.key for a in logical.attributes)
    retry_attributes = {a.key: a.value for a in retried_span.attributes}
    assert {key: retry_attributes[key].int_value for key in reported_usage} == reported_usage
    if not cancel_last:
        single, = (span for span in turn_spans if span.span_id != logical.span_id)
        usage = {a.key: a.value.int_value for a in single.attributes if a.key.startswith("gen_ai.usage.")}
        assert usage == {"gen_ai.usage.input_tokens": 21, "gen_ai.usage.output_tokens": 2}
    observation = await asyncio.to_thread(reader.measurements, run.id, scope="run", scope_id=run.id)
    coverage = observation["observation_summary"]
    assert coverage["availability"] == "observed"
    assert coverage["output_messages_sent"] == len(outputs) and coverage["output_messages_dropped"] == 0
    assert coverage["observer"]["complete"] is True
    assert coverage["observer"]["trace_exported_spans"] == len(spans)
    raw = b"".join(span.SerializeToString() for span in spans)
    assert all(marker not in raw for marker in (b"SENSITIVE", b"TOP_SECRET", b"PRIVATE_OUTPUT"))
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
