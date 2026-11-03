"""Trace diagnostics preserve formal samples and round-trip through real SQLite/HTTP."""
import base64
from dataclasses import fields, replace

from aiohttp.test_utils import TestClient, TestServer
from aiohttp import web
import pytest

from perf_benchmark.app.results import create_app
from perf_benchmark.core.models import Session
from perf_benchmark.core.observation import TraceContext
from perf_benchmark.pipeline.contracts.results import ComputedResultBatch
from perf_benchmark.pipeline.results.measurement import AttemptFact, TurnFact
from perf_benchmark.pipeline.results.metrics import _MetricProcessor
from perf_benchmark.plugins.metrics.standard.backend import StandardMetricsBackend
from tests.metrics.test_groups import fact
from tests.observation.test_results_service import BASE, MONO

pytest_plugins = ("tests.observation.test_results_service",)


def attempt(sampled, *, identity="turn-001", count=600, number=1, status="succeeded"):
    source = replace(fact(identity, completion=count, start=MONO), session_id="session",
                     trial_id="run-test:trial-1", status=status, attempts=number,
                     admitted_ns=MONO - 1_000_000, first_ns=MONO + 1_000_000,
                     last_ns=MONO + count * 1_000_000,
                     response_completed_ns=MONO + (count + 1) * 1_000_000,
                     result_ready_ns=MONO + (count + 2) * 1_000_000,
                     output_event_count=count,
                     response_samples=tuple((MONO + i * 1_000_000, 9, 1) for i in range(1, count + 1)),
                     trace_context=None if sampled is None else TraceContext(
                         "1" * 32, f"{number:016x}", "3" * 16, sampled))
    return AttemptFact(**{f.name: getattr(source, f.name) for f in fields(TurnFact)})


def compute(source, diagnostics=None):
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    try:
        from perf_benchmark.pipeline.context import MetricsContext
        from perf_benchmark.runtime.cancellation import CancellationToken
        ctx = MetricsContext(CancellationToken(), run_id="run-test",
                             sampled_output=None if diagnostics is None else diagnostics.append)
        batch = _MetricProcessor(backend, ctx).write_batch((source,))
        assert batch is not None
        return batch.attempts[0]
    finally:
        backend.close()


def tempo_app(samples):
    async def trace(request):
        spans = []
        for sample in samples:
            if sample.trace.trace_id != request.match_info["trace_id"]:
                continue
            attrs = {"benchmark.turn_id": sample.turn_id, "benchmark.attempt": sample.attempt,
                     "benchmark.captured_outputs": len(sample.timestamps_ns),
                     "benchmark.output_event_count": sample.output_event_count,
                     "benchmark.outputs_truncated": sample.truncated}
            spans.append({"name": "benchmark.output_events",
                "parentSpanId": base64.b64encode(bytes.fromhex(sample.trace.span_id)).decode(),
                "attributes": [{"key": key, "value": {
                    "boolValue" if type(value) is bool else "intValue" if type(value) is int else "stringValue": value}}
                    for key, value in attrs.items()],
                "events": [{"name": "output.event", "timeUnixNano": str(ns + BASE * 1_000_000 - MONO)}
                           for ns in sample.timestamps_ns]})
        return web.json_response({"trace": {"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]}})
    app = web.Application()
    app.router.add_get("/api/v2/traces/{trace_id}", trace)
    return app


def test_trace_capture_is_bounded_without_truncating_formal_statistics():
    diagnostics = []
    results = [compute(attempt(sampled), diagnostics) for sampled in (None, False, True)]
    assert all(not hasattr(result, "output_timestamps_ns") for result in results)
    assert len(diagnostics) == 1
    assert diagnostics[0].timestamps_ns == tuple(MONO + i * 1_000_000 for i in range(1, 513))
    assert diagnostics[0].output_event_count == 600 and diagnostics[0].truncated
    assert results[0].metrics == results[1].metrics == results[2].metrics
    assert results[2].measurements["output_event_count"] == 600
    assert len(attempt(True).response_samples) == 600


async def test_real_roundtrip_trace_gate_sampling_retry_and_missing_tail(store):
    root, _, sink, run, trial = store
    samples = []
    async with TestServer(tempo_app(samples)) as tempo, TestClient(TestServer(
            create_app(root, tempo_url=str(tempo.make_url(""))))) as client:
        disabled = await (await client.get(f"/api/runs/{run.id}/timeline")).json()
        assert disabled["state"] == "trace_disabled" and disabled["items"] == []
        await sink.write_run_measurement("observation", {
            "clock": {"monotonic_ns": MONO, "unix_ns": BASE * 1_000_000, "uncertainty_ns": 7},
            "settings": {"enabled": True, "trace_mode": "debug", "sample_rate": .01},
        })
        sink.write_results(ComputedResultBatch(attempts=(
            compute(attempt(False, identity="turn-002"), samples),
            compute(attempt(True, number=1, status="cancelled"), samples),
            compute(attempt(True, number=2, count=3), samples),
        )))
        await sink.flush()
        url = f"/api/runs/{run.id}/timeline?from={BASE}&to={BASE+1000}"
        data = await (await client.get(url)).json()
        assert data["total"] == 2
        unselected = await (await client.get(url + "&detail=1")).json()
        assert unselected["state"] == "select_turn" and unselected["outputs"] == []
        selected = await (await client.get(url + "&detail=1&selected_turn=turn-002")).json()
        assert selected["outputs"] == []
        assert selected["state"] == "committed_turn_attempts"
        assert len(selected["coverage"]) == 1
        assert selected["coverage"][0]["output_evidence"] == "未采样：无逐输出细节"
        assert selected["coverage"][0]["truncated"] is False
        assert next(row for row in selected["items"] if row["phase"] == "output_receive")["duration_ms"] == 599
        selected = await (await client.get(url + "&detail=1&selected_turn=turn-001")).json()
        assert {row["turn_id"] for row in selected["outputs"]} == {"turn-001"}
        complete_context = await (await client.get(
            url + "&detail=1&selected_turn=turn-001&status=cancelled"
        )).json()
        assert {row["attempt"] for row in complete_context["coverage"]} == {1, 2}
        assert selected["remaining_attempts"] is False
        assert len(data["outputs"]) == 515
        assert {row["attempt"] for row in data["coverage"]} == {1, 2}
        assert data["coverage"][0]["truncated"] is True
        assert data["coverage"][1]["truncated"] is False
        assert data["coverage"][0]["output_evidence"] == "已截断"
        assert data["coverage"][1]["output_evidence"] == "可用"
        assert data["outputs"][0]["interval_ms"] is None
        assert data["outputs"][1]["interval_ms"] == 1
        assert data["outputs"][0]["time"] == BASE + 1
        assert len({row["id"] for row in data["items"]}) == len(data["items"])
        assert {row["turn_id"] for row in data["items"]} == {"turn-001"}
        assert {row["attempt"] for row in data["items"]} == {1, 2}
        assert all(row["label"] for row in data["items"])
        assert all(row["source"] == "diagnostic_trace" for row in data["items"] if row["phase"] == "output_interval")
        assert all(row["source"] == "client_observed" for row in data["items"] if row["phase"] != "output_interval")
        assert not any(row["phase"] == "output_receive" for row in data["items"])
        assert {row["status"] for row in data["items"] if row["attempt"] == 1} == {"cancelled"}
        assert any(row["state"].startswith("输出细节已截断") for row in data["items"])
        assert {row["request"] for row in data["items"]} == {"Trial 1 / Session 1 / Turn 2"}
        assert all("TPOT：" in row["state"] for row in data["items"] if "诊断采样" not in row["state"] and row["state"] != "输出细节已截断")
        assert all(row["phase_source"] == "client_observed" for row in data["coverage"])
        assert data["coverage"][0]["source_record"] == 1
        assert data["coverage"][0]["source_order"] == 0
        assert data["coverage"][0]["source_session_id"] == "dataset-session-0"
        assert data["coverage"][0]["source_turn_id"] == "1"
        assert "selected_turn=turn-001" in data["coverage"][0]["detail_url"]
        assert all("来源记录 #1" in row["state"] for row in data["items"] if "诊断采样" not in row["state"] and row["state"] != "输出细节已截断")
        attempts = await (await client.get(f"/api/runs/{run.id}/attempts?turn_id=turn-001")).json()
        assert [item["attempt"] for item in attempts["items"]] == [1, 2]
        assert attempts["items"][0]["diagnostic_focus"] == "失败或取消"
        assert attempts["items"][1]["diagnostic_focus"] == "上下文"
        assert all(item["context_page_state"] == "本 Turn 已提交 Attempt 均已加载" for item in attempts["items"])
        filtered_attempts = await (await client.get(
            f"/api/runs/{run.id}/attempts?turn_id=turn-001&status=succeeded"
        )).json()
        assert filtered_attempts["items"][0]["retry_wait_ms"] is None
        assert filtered_attempts["items"][0]["retry_wait_state"] == "前一 Attempt 不在本页"
        assert data["coverage"][0]["first_output_wait_ms"] == 1
        assert data["coverage"][0]["output_receive_span_ms"] == 599
        filtered = await (await client.get(url + "&status=cancelled")).json()
        assert filtered["total"] == 1
        assert (await client.get(url + "&timeline_page=0")).status == 400
        assert "SENSITIVE" not in str(data)
        assert all("sample" not in row for row in data["outputs"])


async def test_selected_client_waterfall_uses_committed_facts_without_trace_collection(store, monkeypatch):
    root, _, sink, run, _ = store
    import perf_benchmark.app.results.observation as observation

    async def forbidden(*args):
        pytest.fail("client timing facts must not require a diagnostic backend")

    monkeypatch.setattr(observation, "get_json", forbidden)
    await sink.write_run_measurement("observation", {
        "clock": {"monotonic_ns": MONO, "unix_ns": BASE * 1_000_000, "uncertainty_ns": 7},
        "settings": {"enabled": False, "trace_mode": "benchmark"},
    })
    sink.write_results(ComputedResultBatch(attempts=(compute(attempt(None, count=3)),)))
    await sink.flush()
    async with TestClient(TestServer(create_app(root))) as client:
        url = f"/api/runs/{run.id}/timeline"
        overview = await (await client.get(url)).json()
        assert overview["state"] == "trace_disabled"
        detail_url = url + "?detail=1&selected_turn=turn-001"
        result = await (await client.get(detail_url)).json()
        repeated = await (await client.get(detail_url)).json()
    assert result["state"] == "committed_turn_attempts"
    assert result["outputs"] == []
    assert result["coverage"][0]["output_evidence"] == "未创建 Trace"
    assert [(row["phase"], row["start"], row["end"], row["duration_ms"]) for row in result["items"]] == [
        ("first_output_wait", BASE, BASE + 1, 1),
        ("output_receive", BASE + 1, BASE + 3, 2),
        ("protocol_finish", BASE + 3, BASE + 4, 1),
    ]
    assert [row["id"] for row in result["items"]] == [row["id"] for row in repeated["items"]]
    assert all(row["source"] == "client_observed" for row in result["items"])


async def test_selected_turn_keeps_unsampled_retry_context_across_pages(store):
    root, _, sink, run, _ = store
    await sink.write_run_measurement("observation", {
        "clock": {"monotonic_ns": MONO, "unix_ns": BASE * 1_000_000, "uncertainty_ns": 7},
        "settings": {"enabled": True, "trace_mode": "debug", "sample_rate": .01},
    })
    sink.write_results(ComputedResultBatch(attempts=tuple(
        compute(attempt(number=number, sampled=number == 51, count=3))
        for number in range(1, 52)
    )))
    await sink.flush()
    async with TestClient(TestServer(create_app(root))) as client:
        base = f"/api/runs/{run.id}/timeline?detail=1&selected_turn=turn-001&from={BASE}&to={BASE+1000}"
        first = await (await client.get(base)).json()
        last = await (await client.get(base + "&timeline_page=2")).json()
        assert first["total"] == 51 and len(first["coverage"]) == 50
        assert first["remaining_attempts"] is True and first["outputs"] == []
        assert last["remaining_attempts"] is False
        assert [row["attempt"] for row in last["coverage"]] == [51]
        assert last["outputs"] == []
        assert last["coverage"][0]["output_evidence"] in {"未获得或已过期", "后端不可达"}
        attempts = await (await client.get(f"/api/runs/{run.id}/attempts?turn_id=turn-001&page_size=50")).json()
        assert all(row["context_page_state"] == "仍有 Attempt 未加载" for row in attempts["items"])


async def test_server_evidence_requires_actual_parent_link(store):
    root, _, sink, run, _ = store
    await sink.write_run_measurement("observation", {
        "clock": {"monotonic_ns": MONO, "unix_ns": BASE * 1_000_000, "uncertainty_ns": 7},
        "settings": {"enabled": True, "trace_mode": "debug", "sample_rate": 1},
    })
    sink.write_results(ComputedResultBatch(attempts=(compute(attempt(True, count=3)),)))
    run.status = "succeeded"
    await sink.finalize(run)
    linked = True
    same_trace = True
    def encoded(value):
        return base64.b64encode(bytes.fromhex(value)).decode()
    async def tempo(request):
        assert request.match_info["trace_id"] == "1" * 32
        return web.json_response({"trace": {"resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "vllm"}}]},
            "scopeSpans": [{"spans": [{"traceId": encoded(("1" if same_trace else "4") * 32),
                                        "spanId": encoded("2" * 16),
                                        "parentSpanId": encoded("0000000000000001" if linked else "3" * 16),
                                        "kind": "SPAN_KIND_SERVER"}]}],
        }]}})
    backend = web.Application()
    backend.router.add_get("/api/v2/traces/{trace_id}", tempo)
    async with TestServer(backend) as server, TestClient(TestServer(create_app(root, tempo_url=str(server.make_url(""))))) as client:
        url = f"/api/runs/{run.id}/server-evidence?turn_id=turn-001"
        connected = await (await client.get(url)).json()
        assert connected["items"][0]["state"] == "已取得服务端 Span"
        assert connected["items"][0]["services"] == "vllm"
        same_trace = False
        other_trace = await (await client.get(url)).json()
        assert other_trace["items"][0]["server_spans"] == 0
        assert other_trace["items"][0]["state"] == "未取得服务端证据"
        same_trace = True
        linked = False
        missing = await (await client.get(url)).json()
        assert missing["items"][0]["state"] == "未取得服务端证据"


async def test_server_evidence_keeps_linked_sglang_internal_and_other_kinds_separate(store):
    """Real SGLang Req -> worker INTERNAL ancestry must not become a SERVER Span."""
    root, _, sink, run, _ = store
    await sink.write_run_measurement("observation", {
        "settings": {"enabled": True, "trace_mode": "debug", "sample_rate": 1},
    })
    sink.write_results(ComputedResultBatch(attempts=(compute(attempt(True, count=3)),)))
    run.status = "succeeded"
    await sink.finalize(run)

    def encoded(value):
        return base64.b64encode(bytes.fromhex(value)).decode()

    def span(identity, parent, kind, trace="1" * 32):
        return {"traceId": encoded(trace), "spanId": encoded(identity),
                "parentSpanId": encoded(parent), "kind": kind}

    request = span("2" * 16, "0000000000000001", "SPAN_KIND_INTERNAL")
    spans = [
        span("3" * 16, "2" * 16, 1),
        request,
        dict(request),
        span("4" * 16, "3" * 16, "SPAN_KIND_CLIENT"),
        span("5" * 16, "2" * 16, "SPAN_KIND_SERVER", trace="4" * 32),
        span("6" * 16, "f" * 16, "SPAN_KIND_INTERNAL"),
    ]

    async def tempo(request):
        return web.json_response({"trace": {"resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {
                "stringValue": "perf-validation-sglang-20261102"}}]},
            "scopeSpans": [{"spans": spans}],
        }]}})

    backend = web.Application()
    backend.router.add_get("/api/v2/traces/{trace_id}", tempo)
    async with TestServer(backend) as server, TestClient(TestServer(create_app(
            root, tempo_url=str(server.make_url(""))))) as client:
        response = await client.get(f"/api/runs/{run.id}/server-evidence?turn_id=turn-001")
        row = (await response.json())["items"][0]
    assert row["server_spans"] == 0
    assert row["service_internal_spans"] == 2
    assert row["service_other_spans"] == 1
    assert row["linked_service_spans_by_kind"] == {"SPAN_KIND_INTERNAL": 2, "SPAN_KIND_CLIENT": 1}
    assert row["services"] == "perf-validation-sglang-20261102"
    assert row["state"] == "已取得关联服务内部 Span，未取得 SERVER Span"


async def query_server_payload(store, resource):
    root, _, sink, run, _ = store
    await sink.write_run_measurement("observation", {
        "settings": {"enabled": True, "trace_mode": "debug", "sample_rate": 1},
    })
    sink.write_results(ComputedResultBatch(attempts=(compute(attempt(True, count=3)),)))
    run.status = "succeeded"
    await sink.finalize(run)

    async def tempo(request):
        return web.json_response({"trace": {"resourceSpans": [resource]}})

    backend = web.Application()
    backend.router.add_get("/api/v2/traces/{trace_id}", tempo)
    async with TestServer(backend) as server, TestClient(TestServer(create_app(
            root, tempo_url=str(server.make_url(""))))) as client:
        response = await client.get(f"/api/runs/{run.id}/server-evidence?turn_id=turn-001")
        assert response.status == 200
        return (await response.json())["items"][0]


def linked_internal_resource(service_name):
    def encoded(value):
        return base64.b64encode(bytes.fromhex(value)).decode()
    return {
        "resource": {"attributes": [] if service_name is None else [{
            "key": "service.name", "value": {"stringValue": service_name}}]},
        "scopeSpans": [{"spans": [{"traceId": encoded("1" * 32), "spanId": encoded("2" * 16),
            "parentSpanId": encoded("0000000000000001"), "kind": "SPAN_KIND_INTERNAL"}]}],
    }


@pytest.mark.parametrize("identity", [None, "", "  "])
async def test_missing_service_identity_cannot_prove_external_internal_span(store, identity):
    row = await query_server_payload(store, linked_internal_resource(identity))
    assert row["server_spans"] == 0
    assert row["service_internal_spans"] == 0
    assert row["services"] is None
    assert row["unattributed_linked_spans"] == 1
    assert row["state"] == "关联 Span 的服务身份未知"


@pytest.mark.parametrize("malformed", ["scalar_span", "scalar_resource", "attribute_value", "service_name",
                                      "boolean_kind", "float_kind", "invalid_kind_name"])
async def test_malformed_tempo_span_types_are_unavailable_instead_of_http_500(store, malformed):
    resource = linked_internal_resource("sglang")
    if malformed == "scalar_span":
        resource["scopeSpans"][0]["spans"][0] = True
    elif malformed == "scalar_resource":
        resource = True
    elif malformed == "attribute_value":
        resource["resource"]["attributes"][0]["value"] = 7
    elif malformed == "service_name":
        resource["resource"]["attributes"][0]["value"]["stringValue"] = 7
    elif malformed == "boolean_kind":
        resource["scopeSpans"][0]["spans"][0]["kind"] = True
    else:
        resource["scopeSpans"][0]["spans"][0]["kind"] = 1.0 if malformed == "float_kind" else "SERVER"
    row = await query_server_payload(store, resource)
    assert row["state"] == "Tempo Trace 响应无效"
    assert row["server_spans"] is None
    assert row["service_internal_spans"] is None
    assert row["services"] is None


def test_tpot_is_per_token_and_not_mean_chunk_interval():
    source = attempt(True)
    result = compute(replace(source, usage={"prompt_tokens": 8, "completion_tokens": 1200}))
    assert result.metrics["tpot"].unit == "ms"
    assert result.metrics["tpot"].statistics["value"] == pytest.approx(599 / 1199)
    assert source.response_samples[1][0] - source.response_samples[0][0] == 1_000_000


async def test_zero_intervals_and_non_streaming_have_no_invented_slices(store):
    root, _, sink, run, _ = store
    await sink.write_run_measurement("observation", {
        "clock": {"monotonic_ns": MONO, "unix_ns": BASE * 1_000_000, "uncertainty_ns": 7},
        "settings": {"enabled": True, "trace_mode": "debug", "sample_rate": 1},
    })
    source = attempt(True, count=3)
    stamps = (MONO + 1_000_000, MONO + 1_000_000, MONO + 3_000_000)
    samples = []
    zero = compute(replace(source, response_samples=tuple((ns, 1, 1) for ns in stamps)), samples)
    non_stream = compute(replace(attempt(True, identity="turn-002", count=3), response_mode="non_stream"), samples)
    sink.write_results(ComputedResultBatch(attempts=(zero, non_stream)))
    await sink.flush()
    async with TestServer(tempo_app(samples)) as tempo, TestClient(TestServer(
            create_app(root, tempo_url=str(tempo.make_url(""))))) as client:
        data = await (await client.get(f"/api/runs/{run.id}/timeline?from={BASE}&to={BASE+1000}")).json()
        outputs = [row for row in data["outputs"] if row["request"] == "Trial 1 / Session 1 / Turn 2"]
        assert [row["interval_ms"] for row in outputs] == [None, 0, 2]
        assert all(row["end"] > row["start"] for row in data["items"])
        assert not any("输出 #1 → #2" in row["state"] for row in data["items"] if row["request"] == "Trial 1 / Session 1 / Turn 2")
        assert not any(row["state"].startswith(("客户端等待首输出", "ITL"))
                       for row in data["items"] if row["request"] == "Trial 1 / Session 1 / Turn 3")
        assert next(row for row in data["coverage"] if row["turn_id"] == "turn-002")["tpot"] is None


async def test_timeline_pages_only_sampled_attempts(store):
    root, _, sink, run, _ = store
    await sink.write_run_measurement("observation", {
        "clock": {"monotonic_ns": MONO, "unix_ns": BASE * 1_000_000, "uncertainty_ns": 7},
        "settings": {"enabled": True, "trace_mode": "debug", "sample_rate": 1},
    })
    sampled = compute(attempt(True, count=2))
    unselected = compute(attempt(False, count=2))
    sink.write_results(ComputedResultBatch(attempts=tuple(
        replace(sampled if i >= 50 else unselected, turn_id=f"paged-{i:03}") for i in range(101)
    )))
    await sink.flush()
    async with TestClient(TestServer(create_app(root))) as client:
        url = f"/api/runs/{run.id}/timeline?from={BASE}&to={BASE+1000}"
        first = await (await client.get(url)).json()
        second = await (await client.get(url + "&timeline_page=2")).json()
        assert (first["total"], first["pages"], len(first["coverage"])) == (51, 2, 50)
        assert len(second["coverage"]) == 1 and second["coverage"][0]["turn_id"] == "paged-100"
        assert not {row["turn_id"] for row in first["coverage"]} & {row["turn_id"] for row in second["coverage"]}
        assert first["outputs"] == []
        assert len({row["request"] for row in first["coverage"]}) == 50
        assert all("Turn 未提交" in row["request"] for row in first["coverage"])
        assert all(row["source_record"] is None for row in first["coverage"])


async def test_replayed_source_keeps_distinct_execution_lanes(store):
    root, _, sink, run, trial = store
    await sink.write_run_measurement("observation", {
        "clock": {"monotonic_ns": MONO, "unix_ns": BASE * 1_000_000, "uncertainty_ns": 7},
        "settings": {"enabled": True, "trace_mode": "debug", "sample_rate": 1},
    })
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    try:
        for index in (1, 2):
            session = Session(id=f"replay-{index}", trial_id=trial.id, ordinal=index, turns=[])
            await sink.write_session(session)
            source = replace(attempt(True, identity=f"replayed-{index}", count=2),
                             session_id=session.id, ordinal=0,
                             metadata={"source_order": 107, "source_session_id": "abc", "source_turn_id": "2"})
            turn = TurnFact(**{field.name: getattr(source, field.name) for field in fields(TurnFact)})
            sink.write_results(_MetricProcessor(backend).write_batch((source, turn)))
        await sink.flush()
    finally:
        backend.close()
    async with TestClient(TestServer(create_app(root))) as client:
        data = await (await client.get(f"/api/runs/{run.id}/timeline")).json()
        assert {row["request"] for row in data["coverage"]} == {
            "Trial 1 / Session 2 / Turn 1", "Trial 1 / Session 3 / Turn 1"}
        assert {row["source_record"] for row in data["coverage"]} == {108}
        assert {row["source_session_id"] for row in data["coverage"]} == {"abc"}
        assert {row["source_turn_id"] for row in data["coverage"]} == {"2"}


@pytest.mark.parametrize('status,state', [(404,'未获得或已过期'),(503,'后端不可达')])
async def test_output_details_missing_or_backend_failure_are_not_restored_from_sqlite(store,status,state):
    root, path, sink, run, _ = store
    await sink.write_run_measurement('observation', {
        'clock':{'monotonic_ns':MONO,'unix_ns':BASE*1_000_000,'uncertainty_ns':7},
        'settings':{'enabled':True,'trace_mode':'debug','sample_rate':1},
    })
    sink.write_results(ComputedResultBatch(attempts=(compute(attempt(True,count=3)),)))
    await sink.flush()
    async def unavailable(_):
        return web.Response(status=status)
    app = web.Application()
    app.router.add_get('/api/v2/traces/{trace_id}',unavailable)
    async with TestServer(app) as tempo, TestClient(TestServer(create_app(root,tempo_url=str(tempo.make_url(''))))) as client:
        result = await (await client.get(f'/api/runs/{run.id}/timeline')).json()
        assert result['outputs'] == []
        assert result['coverage'][0]['output_evidence'] == state
        assert result['coverage'][0]['truncated'] is False
    import sqlite3
    with sqlite3.connect(path) as db:
        assert all('timestamps' not in row[1] for row in db.execute('PRAGMA table_info(attempts)'))


@pytest.mark.parametrize("mode,export,evidence", [
    ("observe", True, "Observe：未采集逐输出细节"),
    ("debug", False, "Trace 导出关闭（开销校准）"),
])
async def test_modes_without_exported_outputs_skip_diagnostic_backend(store, monkeypatch, mode, export, evidence):
    root, _, sink, run, _ = store
    import perf_benchmark.app.results.observation as observation

    async def forbidden(*args):
        pytest.fail("mode does not export output events")

    monkeypatch.setattr(observation, "get_json", forbidden)
    await sink.write_run_measurement("observation", {
        "clock": {"monotonic_ns": MONO, "unix_ns": BASE * 1_000_000, "uncertainty_ns": 7},
        "settings": {"enabled": True, "trace_mode": mode, "trace_export": export, "sample_rate": 1},
    })
    sink.write_results(ComputedResultBatch(attempts=(compute(attempt(True, count=3)),)))
    await sink.flush()
    async with TestClient(TestServer(create_app(root))) as client:
        result = await (await client.get(f"/api/runs/{run.id}/timeline")).json()
    assert result["outputs"] == []
    assert result["coverage"][0]["output_evidence"] == evidence
