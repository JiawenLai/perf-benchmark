"""The live view contains only committed public records and sampled diagnostics."""

from dataclasses import replace
from time import time

from aiohttp import web
from aiohttp.test_utils import TestServer
from prometheus_client import CollectorRegistry
import pytest

pytest.importorskip("opentelemetry.sdk")

from perf_benchmark.app.observe import _gpu_samples
from perf_benchmark.pipeline.contracts import ObservationSettings, ResultUpdate, ResultUpdateCursor, ResultUpdatePage
from perf_benchmark.pipeline.contracts.results import MetricPoint, RunRecord, TrialResultRecord
from perf_benchmark.integrations.observation_export import LiveSnapshot, ResultObserver, Telemetry
from tests.observation.test_export import public_record, record


def change(sequence, value, trial_id="trial"):
    return ResultUpdate(sequence, 0, sequence, ('fixture', sequence), value, 'run', trial_id)


async def test_committed_retry_counts_and_late_final_points_are_distinct():
    observer = ResultObserver(Telemetry(CollectorRegistry()), None, ObservationSettings())
    run = RunRecord("run", "fixture", "running", "now", None, "now", None, None, {})
    trial = TrialResultRecord("trial", "run", "first", 0, "running", {}, {}, "now", None, None, 0, 0, 0, 0)
    failed_attempt = public_record("attempt", record(status="failed", attempt=1))
    successful_attempt = public_record("attempt", record(attempt=2))
    successful_turn = public_record("turn", record(attempt=2))
    point = MetricPoint("trial", "trial", "overall", "e2e", "p99", 3.1, "s", "v1", "available", None, "measured")
    first = ResultUpdatePage((change(1, run), change(2, trial), change(3, failed_attempt), change(4, successful_attempt), change(5, successful_turn)), ResultUpdateCursor('db', 5), 7, False, 'v1')
    await observer.consume(first)
    await observer.consume(first)
    view = observer.snapshot.view()
    assert view["counts"]["trial"] == {"attempt": {"failed": 1, "succeeded": 1}, "turn": {"succeeded": 1}}
    assert view["preview"]["trial:e2e"]["n"] == 1
    assert not view["final_metrics"]
    last = ResultUpdatePage((change(6, replace(trial, status='cancelled')), change(7, point)), ResultUpdateCursor('db', 7), 7, True, 'v1')
    await observer.consume(last)
    view = observer.snapshot.view()
    assert view["trials"]["trial"]["status"] == "cancelled"
    assert view["final_metrics"]["trial:trial:overall:e2e:p99"]["value"] == 3.1
    assert view["final_metrics"]["trial:trial:overall:e2e:p99"]["source"] == "measured"


async def test_gpu_query_reports_sample_age_and_unreachable_endpoint():
    stamp = time()

    async def query(request):
        expression = request.query["query"]
        original_time = expression.startswith("timestamp(")
        metric = expression.removeprefix("timestamp(").split("{")[0]
        assert 'benchmark_run_id="run"' in request.query["query"]
        values = {"DCGM_FI_DEV_GPU_UTIL": 42, "DCGM_FI_DEV_FB_USED": 2048,
                  "DCGM_FI_DEV_POWER_USAGE": 120}
        return web.json_response({"status": "success", "data": {"resultType": "vector", "result": [
            {"metric": {"UUID": "gpu-1"}, "value": [stamp, str(stamp if original_time else values[metric])]},
        ]}})

    app = web.Application()
    app.router.add_get("/api/v1/query", query)
    server = TestServer(app)
    await server.start_server()
    try:
        snapshot = LiveSnapshot()
        assert snapshot.view()["gpu"]["state"] == "not_configured"
        await _gpu_samples(snapshot, "run", str(server.make_url("/")).rstrip("/"))
        assert snapshot.view()["gpu"]["state"] == "available"
        assert snapshot.gpu["devices"][0]["memory_mib"] == 2048
        snapshot.gpu["devices"][0]["sample_at"] = time() - 20
        assert snapshot.view()["gpu"]["state"] == "stale"
        await _gpu_samples(snapshot, "run", "http://127.0.0.1:1")
        assert snapshot.view()["gpu"]["state"] == "unavailable"
    finally:
        await server.close()
