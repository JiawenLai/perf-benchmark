"""HTTP acknowledgement failures remain diagnosable independently of request facts."""

import asyncio
import json
import os
from time import monotonic_ns

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

pytest.importorskip("opentelemetry.sdk")
pytest.importorskip("opentelemetry.exporter.otlp.proto.http.trace_exporter")
pytest.importorskip("prometheus_client")
pytest.importorskip("psutil")
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader
from tests.observation.test_direct_scrape_live import fixture, run_config


@pytest.mark.parametrize("fault,reason,status,attempts,complete", [
    ("late_ack", "read_timeout", "", 1, False),
    ("reset_after_accept", "connection_error", "", 2, True),
    ("rejected", "http_status", "400", 1, False),
    ("retryable", "http_status", "503", 2, True),
])
async def test_observer_persists_safe_http_failure_reasons_without_retrying_twice(
    tmp_path, private_sealing_root, fault, reason, status, attempts, complete,
):
    received = []

    async def collect(request):
        batch = ExportTraceServiceRequest.FromString(await request.read())
        spans = [span for resource in batch.resource_spans for scope in resource.scope_spans
                 for span in scope.spans]
        received.append({"at_ns": monotonic_ns(), "span_ids": [span.span_id.hex() for span in spans]})
        if fault == "late_ack":
            await asyncio.sleep(2.5)
        elif fault == "reset_after_accept" and len(received) == 1:
            request.transport.close()
        elif fault == "rejected":
            return web.Response(status=400, text="PRIVATE_RECEIVER_ERROR")
        elif fault == "retryable" and len(received) == 1:
            return web.Response(status=503, text="PRIVATE_RECEIVER_ERROR")
        return web.Response(body=b"", content_type="application/x-protobuf")

    collector = web.Application()
    collector.router.add_post("/PRIVATE_ENDPOINT/v1/traces", collect)
    async with TestServer(collector) as otlp, TestServer(fixture({"reply_delay": 0})) as inference:
        config = run_config(tmp_path, inference.port, "127.0.0.1", tmp_path / "targets")
        config["observation"].update(trace_mode="observe", sample_rate=1,
                                     otlp_endpoint=str(otlp.make_url("/PRIVATE_ENDPOINT/v1/traces")))
        run = await Coordinator().execute(config, base_dir=tmp_path)

    reader = SQLiteResultReader(tmp_path / "run.db")
    summary = reader.measurements(run.id, scope="run", scope_id=run.id)["observation_summary"]["observer"]
    assert run.status == "succeeded"
    turns = tuple(reader.iter_turn_records(run.id))
    assert len(turns) == 1 and turns[0]["status"] == "succeeded"
    assert len(received) == attempts
    assert turns[0]["measurements"]["request"]["response_completed_ns"] < received[0]["at_ns"]
    assert summary["complete"] is complete
    assert summary.get("otlp_http_attempt_diagnostics_available") is True
    assert summary.get(f"perf_benchmark_otlp_http_attempt_failures_total:{reason}:{status}") == 1
    assert summary.get("otlp_http_attempt_failures") == 1
    if complete:
        assert summary["trace_export_failures"] == summary["trace_dropped"] == 0
        assert received[0]["span_ids"] == received[1]["span_ids"]
    else:
        assert summary["trace_export_failures"] == 1
        assert summary["trace_dropped"] == len(received[0]["span_ids"])
    assert "PRIVATE" not in json.dumps(summary)


@pytest.mark.parametrize("common,expected", [(False, "traces"), (True, "common")])
async def test_sdk_credential_provider_keeps_its_session_and_explicit_diagnostic_boundary(
    tmp_path, private_sealing_root, monkeypatch, common, expected,
):
    site = tmp_path / "provider-site"
    distribution = site / "observation_test_provider-1.0.dist-info"
    distribution.mkdir(parents=True)
    (distribution / "METADATA").write_text("Name: observation-test-provider\nVersion: 1.0\n")
    (distribution / "entry_points.txt").write_text(
        "[opentelemetry_otlp_credential_provider]\n"
        "test-traces = observation_test_provider:traces\n"
        "test-common = observation_test_provider:common\n"
    )
    (site / "observation_test_provider.py").write_text(
        "from requests import Session\n"
        "def traces():\n"
        "    session = Session()\n"
        "    session.headers['Authorization'] = 'Bearer PRIVATE-traces'\n"
        "    return session\n"
        "def common():\n"
        "    session = Session()\n"
        "    session.headers['Authorization'] = 'Bearer PRIVATE-common'\n"
        "    return session\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(site) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    monkeypatch.setenv("OTEL_PYTHON_EXPORTER_OTLP_HTTP_TRACES_CREDENTIAL_PROVIDER", "test-traces")
    if common:
        monkeypatch.setenv("OTEL_PYTHON_EXPORTER_OTLP_HTTP_CREDENTIAL_PROVIDER", "test-common")
    else:
        monkeypatch.delenv("OTEL_PYTHON_EXPORTER_OTLP_HTTP_CREDENTIAL_PROVIDER", raising=False)
    authorization = []

    async def collect(request):
        authorization.append(request.headers.get("Authorization"))
        await request.read()
        if authorization[-1] != f"Bearer PRIVATE-{expected}":
            return web.Response(status=401)
        return web.Response(body=b"", content_type="application/x-protobuf")

    collector = web.Application()
    collector.router.add_post("/v1/traces", collect)
    async with TestServer(collector) as otlp, TestServer(fixture({"reply_delay": 0})) as inference:
        config = run_config(tmp_path, inference.port, "127.0.0.1", tmp_path / "targets")
        config["observation"].update(trace_mode="observe", sample_rate=1,
                                     otlp_endpoint=str(otlp.make_url("/v1/traces")))
        run = await Coordinator().execute(config, base_dir=tmp_path)
    reader = SQLiteResultReader(tmp_path / "run.db")
    summary = reader.measurements(run.id, scope="run", scope_id=run.id)["observation_summary"]["observer"]
    assert authorization == [f"Bearer PRIVATE-{expected}"]
    assert run.status == "succeeded" and summary["complete"]
    assert summary["trace_export_failures"] == 0
    assert summary.get("otlp_http_attempt_diagnostics_available") is False
    assert "PRIVATE" not in json.dumps(summary)


async def test_missing_sdk_credential_provider_still_fails_before_request_execution(
    tmp_path, private_sealing_root, monkeypatch,
):
    monkeypatch.setenv("OTEL_PYTHON_EXPORTER_OTLP_HTTP_CREDENTIAL_PROVIDER", "missing-test-provider")
    monkeypatch.delenv("OTEL_PYTHON_EXPORTER_OTLP_HTTP_TRACES_CREDENTIAL_PROVIDER", raising=False)
    async with TestServer(fixture({"reply_delay": 0})) as inference:
        config = run_config(tmp_path, inference.port, "127.0.0.1", tmp_path / "targets")
        config["observation"].update(trace_mode="observe", sample_rate=0,
                                     otlp_endpoint=str(inference.make_url("/v1/traces")))
        with pytest.raises(RuntimeError, match="Observer startup failed"):
            await Coordinator().execute(config, base_dir=tmp_path)
    reader = SQLiteResultReader(tmp_path / "run.db")
    assert tuple(reader.iter_attempt_records(reader.run_ids()[0])) == ()
