"""Real persisted Top queries and bounded Prometheus previews; values are fixtures."""

from datetime import datetime, timezone

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

from perf_benchmark.app.results import create_app
from perf_benchmark.core.models import LifecycleMeasurements, RequestMeasurements, Session, Trial, TurnMeasurements
from perf_benchmark.pipeline.contracts.results import AttemptResultRecord, ComputedResultBatch, ScalarMetricRecord, TurnResultRecord
from tests.result_records import frozen_record
from tests.observation.test_results_service import BASE, MONO, iso, store  # noqa: F401


async def ranked_rows(sink, run, trial):
    extra = Trial(id="second-trial", name="C4", run_id=run.id, ordinal=1, status="running", started_at=iso(BASE))
    await sink.write_trial(extra)
    session = Session(id="second-session", trial_id=extra.id, turns=[])
    await sink.write_session(session)
    turns, attempts = [], []
    for i in range(11):
        second = i == 10
        identity = f"rank-{i:02}"
        session_id = session.id if second else "session"
        start = MONO + (300 + i) * 1_000_000_000
        request = RequestMeasurements(attempts=1, admitted_ns=start, started_ns=start,
                                      result_ready_ns=start + 500_000_000, response_completed_ns=start + 500_000_000)
        value = None if i == 9 else 9000 if i == 8 else 100 if second else i + 1
        metric = ScalarMetricRecord("ms" if i == 8 else "s", "unavailable" if i == 7 else "available",
                                    "fixture_unavailable" if i == 7 else None, "fixture", {"value": value})
        # A different saved Attempt value proves ranking restores final-Turn
        # patches rather than silently substituting its final Attempt.
        attempts.append(frozen_record(AttemptResultRecord, identity, session_id, 1, "succeeded", None, None,
            request, {}, {"e2e": ScalarMetricRecord("s", "available", None, "fixture", {"value": 1000})},
            None, None, None, None, {}))
        turns.append(frozen_record(TurnResultRecord,
            id=identity, session_id=session_id, ordinal=121 + i, status="succeeded",
            started_at=iso(BASE + 300000 + i * 1000), finished_at=iso(BASE + 300500 + i * 1000),
            error=None, estimated_input_tokens=None, reference_output_tokens=None, requested_output_tokens=None,
            usage={"prompt_tokens": 50, "completion_tokens": 5, "cached_tokens": 0},
            measurements=TurnMeasurements(LifecycleMeasurements(start, start + 500_000_000), request, start),
            metrics={"e2e": metric}, metadata={"source_order": i}))
    sink.write_results(ComputedResultBatch(turns=tuple(turns), attempts=tuple(attempts)))
    await sink.flush()


async def test_top_orders_entire_filtered_result_and_restores_final_turn_values(store):
    root, _, sink, run, trial = store
    await ranked_rows(sink, run, trial)
    async with TestClient(TestServer(create_app(root))) as client:
        url = f"/api/runs/{run.id}/request-top"
        result = await (await client.get(url)).json()
        assert result["total"] == 132
        assert [r["turn_id"] for r in result["items"]] == ["rank-10", "rank-08", "rank-06", "rank-05", "rank-04"]
        assert (result["items"][1]["e2e"], result["items"][1]["e2e_unit"]) == (9000, "ms")
        scoped = await (await client.get(url, params={"trial": trial.id, "from": BASE + 304000, "to": BASE + 306500})).json()
        assert [r["turn_id"] for r in scoped["items"]] == ["rank-06", "rank-05", "rank-04"]
        assert scoped["pagination"][0]["page_size"] == 5
        assert (await client.get(url, params={"sort": "arbitrary"})).status == 400
        assert (await client.get("/api/runs/unknown/request-top")).status == 404


async def test_top_archive_uses_same_detail_expiry(store, monkeypatch):
    from perf_benchmark.plugins.saver.sqlite import archive
    root, _, sink, run, _ = store
    run.status, run.finished_at = "cancelled", iso(BASE + 600000)
    await sink.finalize(run)
    monkeypatch.setattr(archive, "utc_now", lambda: datetime.fromtimestamp((BASE + 9 * 86400000) / 1000, timezone.utc))
    async with TestClient(TestServer(create_app(root))) as client:
        response = await client.get(f"/api/runs/{run.id}/request-top")
        assert response.status == 410
        assert (await response.json())["reason"] == "detail_expired"


async def test_monitor_fixed_queries_units_labels_and_series_limits(store, monkeypatch):
    import perf_benchmark.app.results.monitor as module
    root, _, _, run, trial = store
    monkeypatch.setattr(module, "time", lambda: BASE / 1000 + 300)
    queries = []
    async def prom(request):
        query = request.query["query"]
        queries.append(dict(request.query))
        rows = [{"metric": {"__name__": "vllm:num_requests_running", "instance": "shared:8000"},
                 "values": [[BASE / 1000 + 299, "2"], [BASE / 1000 + 300, "3"]]}]
        if query.startswith("perf_benchmark_resource"):
            rows = [{"metric": {"__name__": "perf_benchmark_resource", "metric": "cpu_percent", "process": f"worker-{i}"},
                     "values": [[BASE / 1000 + 299, "25"], [BASE / 1000 + 300, "0"]]} for i in range(11)]
        return web.json_response({"status": "success", "data": {"resultType": "matrix", "result": rows}})
    backend = web.Application()
    backend.router.add_get("/api/v1/query_range", prom)
    async with TestServer(backend) as server, TestClient(TestServer(create_app(root, prometheus_url=str(server.make_url(""))))) as client:
        url = f"/api/runs/{run.id}/monitor"
        data = await (await client.get(url, params={"trial": trial.id, "from": BASE, "to": BASE + 300000})).json()
        assert data["scope"] == "run_resource" and data["trial"] == trial.id
        assert data["point_limit"] == 60 and data["wire_limit_bytes"] == 4 * 1024 * 1024
        tool, service, gpu = data["items"]
        assert tool["truncated"] and len(tool["series"]) == 10
        assert tool["series"][0]["unit"] == "%" and tool["series"][0]["value"] == 0
        assert tool["series"][0]["labels"]["process"].startswith("worker-")
        assert service["series"][0]["value"] == 3 and service["series"][0]["unit"] == "requests"
        assert gpu["state"] == "not_configured" and gpu["series"] == []
        assert len(queries) == 2
        assert all('benchmark_run_id="run-test"' in q["query"] and 'observer_replay="0"' in q["query"] for q in queries)
        assert all(float(q["step"]) >= 6 for q in queries)
        assert (await client.get(url, params={"query": "arbitrary_promql"})).status == 400
        assert len(queries) == 2
        monkeypatch.setattr(module, "time", lambda: BASE / 1000 + 9 * 86400)
        expired = await (await client.get(url, params={"from": BASE, "to": BASE + 300000})).json()
        assert expired["items"][0]["state"] == "expired"
        assert len(queries) == 2


async def test_monitor_disabled_runtime_with_clock_does_not_query_replay_resources(store, monkeypatch):
    import perf_benchmark.app.results.monitor as module
    from perf_benchmark.app.observe import discovery_targets
    from perf_benchmark.core.observation import ObservationSettings
    root, _, sink, run, _ = store
    # The Host always saves a clock/settings record, even when it does not
    # start Observation. Its presence must not imply resource collection.
    await sink.write_run_measurement("observation", {
        "clock": {"monotonic_ns": MONO, "unix_ns": BASE * 1_000_000, "uncertainty_ns": 7},
        "settings": {"enabled": False, "trace_mode": "benchmark", "targets": {}},
    })
    await sink.flush()
    monkeypatch.setattr(module, "time", lambda: BASE / 1000 + 300)
    calls = []
    async def unexpected(*args, **kwargs):
        calls.append(args)
        raise AssertionError("disabled diagnostic collection must not query Prometheus")
    monkeypatch.setattr(module, "get_json", unexpected)
    replay = discovery_targets(ObservationSettings(enabled=False), run.id, 9999, "replay", replay=True)
    assert replay["benchmark"][0]["labels"]["observer_replay"] == "1"
    assert replay["engines"] == replay["gpu"] == []
    async with TestClient(TestServer(create_app(root))) as client:
        data = await (await client.get(f"/api/runs/{run.id}/monitor", params={"from": BASE, "to": BASE + 300000})).json()
        assert all(group["state"] == "not_configured" and group["series"] == [] for group in data["items"])
        assert calls == []


@pytest.mark.parametrize("kind", ["unreachable", "too_many_points", "too_large", "null_labels", "list_labels", "string_labels"])
async def test_monitor_does_not_fill_failed_or_unbounded_samples_with_zero(store, monkeypatch, kind):
    import perf_benchmark.app.results.monitor as module
    root, _, _, run, _ = store
    monkeypatch.setattr(module, "time", lambda: BASE / 1000 + 300)
    async def prom(request):
        if kind == "unreachable":
            raise web.HTTPServiceUnavailable()
        if kind == "too_large":
            return web.Response(body=b"x" * (4 * 1024 * 1024 + 1))
        if kind.endswith("_labels"):
            return web.json_response({"status": "success", "data": {"resultType": "matrix", "result": [{
                "metric": {"null_labels": None, "list_labels": [], "string_labels": "bad"}[kind],
                "values": [[BASE / 1000, "1"]],
            }]}})
        return web.json_response({"status": "success", "data": {"resultType": "matrix", "result": [{
            "metric": {"__name__": "perf_benchmark_resource", "metric": "cpu_percent"},
            "values": [[BASE / 1000 + i, "1"] for i in range(61)],
        }]}})
    backend = web.Application()
    backend.router.add_get("/api/v1/query_range", prom)
    async with TestServer(backend) as server, TestClient(TestServer(create_app(root, prometheus_url=str(server.make_url(""))))) as client:
        response = await client.get(f"/api/runs/{run.id}/monitor", params={"from": BASE, "to": BASE + 300000})
        data = await response.json()
        assert data["items"][0]["state"] == ("backend_unreachable" if kind == "unreachable" else "invalid_response")
        assert data["items"][0]["series"] == []
