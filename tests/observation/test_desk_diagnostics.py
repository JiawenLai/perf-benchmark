"""Real persisted Top queries and bounded Prometheus previews; values are fixtures."""

from datetime import datetime, timezone
import asyncio
from types import SimpleNamespace

from aiohttp import DummyCookieJar, web
from aiohttp.test_utils import TestClient, TestServer
import pytest

from perf_benchmark.app.results import create_app
from perf_benchmark.core.models import LifecycleMeasurements, RequestMeasurements, Session, Trial, TurnMeasurements
from perf_benchmark.pipeline.contracts.results import AttemptResultRecord, ComputedResultBatch, ScalarMetricRecord, TurnResultRecord
from tests.result_records import frozen_record
from tests.observation.test_results_service import BASE, MONO, iso, store as store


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
        end, step = float(request.query["end"]), float(request.query["step"])
        rows = [{"metric": {"__name__": "vllm:num_requests_running", "instance": "shared:8000"},
                 "values": [[end - step, "2"], [end, "3"]]}]
        if "perf_benchmark_resource{" in query:
            rows = [{"metric": {"__name__": "perf_benchmark_resource", "metric": "cpu_percent", "process": f"worker-{i}"},
                     "values": [[end - step, "25"], [end, "0"]]} for i in range(11)]
        rows += [{"metric": {"perf_benchmark_projection": row["metric"]["__name__"] + ":stamp",
                              **{key: value for key, value in row["metric"].items() if key != "__name__"}},
                  "values": [[stamp, str(stamp - 1)] for stamp, _ in row["values"]]} for row in rows]
        for row in rows:
            if "__name__" in row["metric"]:
                row["metric"]["perf_benchmark_projection"] = row["metric"]["__name__"] + ":value"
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
        series = tool["series"][0]
        assert series["state"] == "fresh" and series["sample_time_basis"] == "collector_sample"
        assert series["points"][-1]["sample_at_ms"] == BASE + 299000
        assert series["points"][0]["value"] is None and series["points"][0]["reason"] == "missing"
        assert data["evaluation_count"] == len(series["points"]) <= 60
        assert series["points"][-1]["evaluated_at_ms"] == data["to_ms"]
        assert tool["series"][0]["labels"]["process"].startswith("worker-")
        assert service["series"][0]["value"] == 3 and service["series"][0]["unit"] == "requests"
        assert gpu["state"] == "not_configured" and gpu["series"] == []
        assert len(queries) == 2
        assert all('benchmark_run_id="run-test"' in q["query"] and 'observer_replay="0"' in q["query"] for q in queries)
        assert all(float(q["step"]) >= 6 for q in queries)
        assert (await client.get(url, params={"query": "arbitrary_promql"})).status == 400
        assert (await client.get(url, params={"group": "unknown"})).status == 400
        assert len(queries) == 2
        params = {"trial": trial.id, "from": BASE, "to": BASE + 300000}
        for expected in (service, tool, gpu):
            queries.clear()
            response = await client.get(url, params={**params, "group": expected["group"]})
            assert response.status == 200
            assert await response.json() == {**data, "items": [expected]}
            assert len(queries) == (0 if expected is gpu else 1)
        monkeypatch.setattr(module, "time", lambda: BASE / 1000 + 9 * 86400)
        expired = await (await client.get(url, params={**params, "group": "service"})).json()
        expired_service, = expired["items"]
        assert expired_service["group"] == "service" and expired_service["state"] == "expired"
        assert queries == []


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
    monkeypatch.setattr(module, "read_range_samples", unexpected)
    replay = discovery_targets(ObservationSettings(enabled=False), run.id, 9999, "replay", replay=True)
    assert replay["benchmark"][0]["labels"]["observer_replay"] == "1"
    assert replay["engines"] == replay["gpu"] == []
    async with TestClient(TestServer(create_app(root))) as client:
        data = await (await client.get(f"/api/runs/{run.id}/monitor", params={"from": BASE, "to": BASE + 300000})).json()
        assert all(group["state"] == "not_configured" and group["series"] == [] for group in data["items"])
        assert calls == []


@pytest.mark.parametrize("conflicting", [False, True])
async def test_monitor_shared_gpu_matches_bound_targets_and_clips_source_time(store, monkeypatch, conflicting):
    import perf_benchmark.app.results.monitor as module
    root, _, sink, run, _ = store
    await sink.write_run_measurement("observation", {
        "settings": {"enabled": True, "targets": {"shared_gpu": ["lab.dcgm"], "engines": [{}]}},
    })
    await sink.flush()
    monkeypatch.setattr(module, "time", lambda: BASE / 1000 + 300)
    metric = "DCGM_FI_DEV_GPU_UTIL"
    query_calls = []

    async def prom(request):
        query = request.query["query"]
        query_calls.append(query)
        rows = []
        if metric in query:
            start, end = BASE / 1000 + .15, BASE / 1000 + 1.15
            assert (float(request.query["start"]), float(request.query["end"])) == (start, end)
            for target, instance in (("lab.dcgm", "bound:9400"), ("labXdcgm", "unbound:9400"),
                                     *(("lab.dcgm", "conflict:9400"),) * conflicting):
                labels = {"job": "gpu-shared", "gpu_target_id": target, "instance": instance,
                          "gpu": "0", "UUID": instance}
                rows.extend([
                    {"metric": {**labels, "__name__": metric, "perf_benchmark_projection": metric + ":value"},
                     "values": [[start, "42"], [end, "0"]]},
                    {"metric": {**labels, "perf_benchmark_projection": metric + ":stamp"},
                     "values": [[start, str((BASE - 1) / 1000)], [end, str((BASE + 1000) / 1000)]]},
                ])
        return web.json_response({"status": "success", "data": {"resultType": "matrix", "result": rows}})

    backend = web.Application()
    backend.router.add_get("/api/v1/query_range", prom)
    run.status, run.finished_at = "succeeded", iso(BASE + 1150)
    await sink.finalize(run)
    async with TestServer(backend) as server, TestClient(TestServer(create_app(
        root, prometheus_url=str(server.make_url("")),
    ))) as client:
        url = f"/api/runs/{run.id}/monitor"
        params = {"from": BASE - 1000, "to": BASE + 2000}
        response = await client.get(url, params=params)
        assert response.status == 200
        data = await response.json()
        gpu = next(group for group in data["items"] if group["group"] == "gpu")
        assert gpu["scope"] == "shared_device"
        assert gpu["query_window"] == {
            "from_ms": BASE + 150, "to_ms": BASE + 1150, "evaluation_count": 2,
        }
        assert (data["from_ms"], data["to_ms"], data["evaluation_count"]) == (BASE - 1000, BASE + 2000, 4)
        assert all("query_window" not in group for group in data["items"] if group["group"] != "gpu")
        assert len(query_calls) == 3
        shared_query = next(query for query in query_calls if metric in query)
        assert 'job="gpu-shared"' in shared_query and "gpu_target_id=~" in shared_query
        assert "benchmark_run_id" not in shared_query
        query_calls.clear()
        response = await client.get(url, params={**params, "group": "gpu"})
        assert response.status == 200
        assert await response.json() == {**data, "items": [gpu]}
        assert query_calls == [shared_query]
        query_calls.clear()
        response = await client.get(url, params={"from": BASE - 1000, "to": BASE - 1, "group": "gpu"})
        assert response.status == 200
        empty, = (await response.json())["items"]
        assert empty["state"] == "no_samples" and "query_window" not in empty
        assert not query_calls
        assert all(row["labels"]["gpu_target_id"] == "lab.dcgm" for row in gpu["series"])
        if conflicting:
            assert len(gpu["series"]) == 2 and gpu["state"] == "unknown"
            assert all(row["points"][1]["reason"] == "invalid_identity" and row["last_observation"] is None
                       for row in gpu["series"])
        else:
            assert len(gpu["series"]) == 1 and gpu["state"] == "available"
            row, = gpu["series"]
            before, during = row["points"]
            assert before["sample_at_ms"] == BASE - 1 and before["reason"] == "outside_window"
            assert during["sample_at_ms"] == BASE + 1000 and during["value"] == 0
            assert during["evaluated_at_ms"] == BASE + 1150
            assert row["available_evaluations"] == 1
            assert row["last_observation"]["sample_at_ms"] == BASE + 1000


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


def sample_series(metric, labels, values):
    return {"metric": metric, "labels": labels, "points": [
        {"evaluated_at_ms": tick, "sample_at_ms": stamp, "value": value,
         "availability": "available" if value is not None else "unavailable",
         "reason": None if value is not None else "missing"} for tick, stamp, value in values]}


async def test_monitor_can_select_each_ascend_card_before_preview_truncation(store, monkeypatch):
    import perf_benchmark.app.results.monitor as module
    root, _, sink, run, _ = store
    await sink.write_run_measurement("observation", {"settings": {"targets": {"gpu": [{}]}}})
    await sink.flush()
    monkeypatch.setattr(module, "time", lambda: BASE / 1000 + 1)
    values = {"npu_chip_info_utilization": (0, "%"), "npu_chip_info_hbm_used_memory": (8192, "MB"),
              "npu_chip_info_power": (104.5, "W")}
    async def samples(client, url, queries, **kwargs):
        return [sample_series(q.name, {"instance": "host", "id": card, "vdie_id": "uuid-" + card},
                              [(BASE + 1000, BASE, values[q.name][0])])
                for q in queries if q.name in values for card in ("0", "1")]
    monkeypatch.setattr(module, "read_range_samples", samples)
    async with TestClient(TestServer(create_app(root))) as client:
        url = f"/api/runs/{run.id}/monitor"
        params = {"group": "gpu", "from": BASE, "to": BASE + 1000}
        overview, = (await (await client.get(url, params=params)).json())["items"]
        assert overview["truncated"]
        assert [d["label"] for d in overview["devices"]] == ["host · NPU 0", "host · NPU 1"]
        for card, device in enumerate(overview["devices"]):
            group, = (await (await client.get(url, params={**params, "device": device["key"]})).json())["items"]
            assert not group["truncated"]
            assert {r["metric"]: (r["value"], r["unit"]) for r in group["series"]} == values
            assert all(r["labels"]["id"] == str(card) for r in group["series"])


def test_monitor_history_point_age_and_latest_summary_are_independent():
    from perf_benchmark.app.results.monitor import _series
    samples = [sample_series("perf_benchmark_resource", {"metric": "cpu_percent", "process": "benchmark"},
                             [(10000, 9000, 0), (16000, 9000, 7), (22000, None, None)])]
    rows, truncated = _series(samples, "client", ("cpu_percent",), 10)
    row = rows[0]
    assert not truncated
    assert [point["state"] for point in row["points"]] == ["fresh", "stale", "unknown"]
    assert [point["value"] for point in row["points"]] == [0, None, None]
    assert row["value"] is None and row["reason"] == "missing"
    assert row["last_observation"] == {"value": 7, "sample_at_ms": 9000, "evaluated_at_ms": 16000}
    assert row["available_evaluations"] == 1


def test_monitor_target_identity_precedes_display_truncation():
    from perf_benchmark.app.results.monitor import _series
    name = "vllm:num_requests_running"
    samples = [sample_series(name, {"instance": "a" * 160 + suffix}, [(10000, 9000, 0)]) for suffix in ("x", "y")]
    rows, _ = _series(samples, "service", (name,), 6)
    assert len(rows) == 2 and rows[0]["series_id"] != rows[1]["series_id"]
    assert rows[0]["labels"] == rows[1]["labels"]
    assert rows[0]["identity"] != rows[1]["identity"]


@pytest.mark.parametrize("extra,reason", [
    ({"gpu": ""}, "invalid_identity"), ({"instance": ""}, "invalid_identity"),
    ({"GPU_I_ID": "0"}, "unsupported_scope"), ({"GPU_CI_ID": "0"}, "unsupported_scope"),
    ({"GPU_I_PROFILE": "1g.5gb"}, "unsupported_scope"),
])
def test_monitor_gpu_rejects_ambiguous_device_scope(extra, reason):
    from perf_benchmark.app.results.monitor import _series
    name = "DCGM_FI_DEV_GPU_UTIL"
    rows, _ = _series([sample_series(name, {"instance": "a", "gpu": "0", **extra}, [(10000, 9000, 1)])],
                      "gpu", (name,), 4)
    assert rows[0]["reason"] == reason and rows[0]["value"] is None


@pytest.mark.parametrize("name,memory,device_id,uuid", [
    ("DCGM_FI_DEV_GPU_UTIL", "DCGM_FI_DEV_FB_USED", "gpu", "UUID"),
    ("npu_chip_info_utilization", "npu_chip_info_hbm_used_memory", "id", "vdie_id"),
])
def test_monitor_gpu_same_number_is_distinct_and_conflicts_do_not_cross_ticks(name, memory, device_id, uuid):
    from perf_benchmark.app.results.monitor import _series
    rows, _ = _series([
        sample_series(name, {"instance": "a", device_id: "0", uuid: "one"}, [(10000, 9000, 1), (20000, None, None)]),
        sample_series(name, {"instance": "b", device_id: "0"}, [(10000, 9000, 2), (20000, 19000, 3)]),
        sample_series(memory, {"instance": "a", device_id: "0", uuid: "two"}, [(10000, 9000, 4), (20000, 19000, 5)]),
    ], "gpu", (name, memory), 4)
    a = [row for row in rows if row["identity"]["instance"] == "a"]
    assert all(row["points"][0]["reason"] == "invalid_identity" for row in a)
    assert next(row for row in a if row["metric"] == memory)["value"] == 5
    assert next(row for row in rows if row["identity"]["instance"] == "b")["value"] == 3
    duplicates, _ = _series([
        sample_series(name, {"instance": "a", device_id: "0", "pod_name": pod}, [(10000, 9000, 1)]) for pod in ("a", "b")
    ], "gpu", (name,), 4)
    assert all(row["reason"] == "duplicate_series" for row in duplicates)


async def test_diagnostic_session_reuses_connections_and_closes_with_application(store, monkeypatch):
    import perf_benchmark.app.results.monitor as module
    from perf_benchmark.app.results.observation import CLIENT
    root, _, _, run, _ = store
    monkeypatch.setattr(module, "time", lambda: BASE / 1000 + 300)
    transports = set()
    async def prom(request):
        transports.add(request.transport)
        return web.json_response({"status": "success", "data": {"resultType": "matrix", "result": []}})
    backend = web.Application()
    backend.router.add_get("/api/v1/query_range", prom)
    async with TestServer(backend) as server:
        app = create_app(root, prometheus_url=str(server.make_url("")))
        async with TestClient(TestServer(app)) as client:
            session = app[CLIENT]
            assert session.connector.limit == 12 and session.connector.limit_per_host == 12
            assert isinstance(session.cookie_jar, DummyCookieJar)
            for _ in range(3):
                response = await client.get(f"/api/runs/{run.id}/monitor", params={"from": BASE, "to": BASE + 300000})
                assert response.status == 200
                body = await response.json()
                assert body["items"][0]["state"] == "unknown"
                assert body["items"][0]["series"] == []
                assert app[CLIENT] is session and not session.closed
            assert len(transports) == 2
        assert session.closed


async def test_monitor_cancellation_awaits_all_group_queries(store, monkeypatch):
    import perf_benchmark.app.results.monitor as module
    root, _, _, run, _ = store
    monkeypatch.setattr(module, "time", lambda: BASE / 1000 + 300)
    started, cleaned, ready = [], [], asyncio.Event()
    async def query(*args, **kwargs):
        started.append(args[2])
        if len(started) == 2:
            ready.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaned.append(args[2])
    monkeypatch.setattr(module, "read_range_samples", query)
    app = create_app(root)
    async with TestServer(app):
        request = SimpleNamespace(app=app, match_info={"run_id": run.id}, query={"from": str(BASE), "to": str(BASE + 300000)})
        task = asyncio.create_task(module.monitor(request))
        await asyncio.wait_for(ready.wait(), 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(cleaned) == len(started) == 2


async def test_annotations_remaining_deadline_preserves_formal_boundaries(monkeypatch):
    import json
    import perf_benchmark.app.results.observation as module
    from perf_benchmark.app.results.service import SERVICE

    clock, cancelled = [100.0], asyncio.Event()
    run = SimpleNamespace(preparing_at=iso(BASE), started_at=iso(BASE + 1000), finished_at=iso(BASE + 2000))
    reads = iter(((run, []), (run, {"settings": {"enabled": True, "trace_mode": "observe"}})))
    async def read(_operation):
        clock[0] = 103.9
        return next(reads)
    async def slow_tempo_search(_client, _url, _params):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    monkeypatch.setattr(module, "get_json", slow_tempo_search)
    app = {SERVICE: SimpleNamespace(read=read), module.CLIENT: object(), module.BACKENDS: {"tempo": "http://tempo"}}
    request = SimpleNamespace(app=app, match_info={"run_id": "run"}, query={"diagnostics": "true"})
    response = await asyncio.wait_for(module.annotations(request), 1)
    assert cancelled.is_set()
    assert json.loads(response.body)["items"] == [{"time": BASE, "timeEnd": BASE + 1000,
                                                  "text": "Run preparation", "tags": "preparation"}]
