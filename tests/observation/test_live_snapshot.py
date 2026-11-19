"""The live view contains only committed public records and sampled diagnostics."""

from dataclasses import replace
from types import SimpleNamespace

from aiohttp import ClientSession, ClientTimeout, web
from aiohttp.test_utils import TestServer
from prometheus_client import CollectorRegistry
import pytest

pytest.importorskip("opentelemetry.sdk")

from perf_benchmark.app.observe import _gpu_loop, _gpu_samples
from perf_benchmark.integrations.device_metrics import DCGM, DEVICE_GAUGES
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


@pytest.fixture
async def gpu_feed(monkeypatch):
    import perf_benchmark.app.observe as observer_module
    import perf_benchmark.integrations.observation_export as export_module
    now, series, requests = [2_000_000_000.0], [], []
    monkeypatch.setattr(observer_module, "time", lambda: now[0])
    monkeypatch.setattr(export_module, "time", lambda: now[0])
    async def query(request):
        expression = request.query["query"]
        if 'job="gpu-shared"' not in expression:
            assert 'benchmark_run_id="run"' in expression
        requests.append(dict(request.query))
        evaluated = float(request.query["time"])
        rows = []
        for item in series:
            if "value" in item:
                rows.append({"metric": {"__name__": item["metric"],
                                        "perf_benchmark_projection": item["metric"] + ":value", **item["labels"]},
                             "value": [evaluated, str(item["value"])]})
            if "stamp" in item:
                rows.append({"metric": {"perf_benchmark_projection": item["metric"] + ":stamp",
                                        **item.get("time_labels", item["labels"])},
                             "value": [evaluated, str(item["stamp"])]})
        return web.json_response({"status": "success", "data": {"resultType": "vector", "result": rows}})

    app = web.Application()
    app.router.add_get("/api/v1/query", query)
    server = TestServer(app)
    await server.start_server()

    def add(field="utilization", value=42, *, labels=None, age=1):
        metric = next(metric for metric, gauge in DCGM.items() if gauge.field == field)
        item = {"metric": metric, "labels": labels if labels is not None else {"instance": "a:9400", "gpu": "0"},
                "value": value, "stamp": now[0] - age}
        series.append(item)
        return item

    try:
        async with ClientSession(timeout=ClientTimeout(total=1)) as client:
            snapshot = LiveSnapshot()
            async def sample(**kwargs):
                await _gpu_samples(snapshot, "run", str(server.make_url("/")).rstrip("/"), client, **kwargs)
                return snapshot.view()["gpu"]
            yield SimpleNamespace(add=add, series=series, sample=sample, snapshot=snapshot, now=now,
                                  requests=requests, client=client)
    finally:
        await server.close()


async def test_gpu_query_reports_sample_age_and_unreachable_endpoint(gpu_feed):
    feed = gpu_feed
    assert feed.snapshot.view()["gpu"]["state"] == "not_configured"
    for field, value in (("utilization", 42), ("memory_mib", 2048), ("power_watts", 120)):
        feed.add(field, value, labels={"instance": "a:9400", "gpu": "0", "UUID": "gpu-1"})
    gpu = await feed.sample()
    assert gpu["state"] == "available"
    assert gpu["devices"][0]["fields"]["memory_mib"]["value"] == 2048
    assert len(feed.requests) == 1
    assert all(f"timestamp({name}" in feed.requests[0]["query"] for name in DEVICE_GAUGES)
    feed.now[0] += 20
    assert feed.snapshot.view()["gpu"]["state"] == "stale"
    assert feed.snapshot.gpu["devices"][0]["fields"]["memory_mib"]["availability"] == "available"
    await _gpu_samples(feed.snapshot, "run", "http://127.0.0.1:1", feed.client)
    assert feed.snapshot.view()["gpu"] == {"state": "unavailable", "devices": [], "reasons": {"query_failed": 1}}


async def test_gpu_identity_keeps_same_number_on_two_hosts_separate(gpu_feed):
    for instance, value in (("a:9400", 11), ("b:9400", 22)):
        gpu_feed.add(value=value, labels={"instance": instance, "gpu": "0"})
    gpu = await gpu_feed.sample()
    assert [(device["instance"], device["gpu"], device["fields"]["utilization"]["value"])
            for device in gpu["devices"]] == [("a:9400", "0", 11), ("b:9400", "0", 22)]
    assert all(device["uuid"] is None for device in gpu["devices"])


async def test_ascend_samples_use_exporter_id_and_native_units_alongside_dcgm(gpu_feed, monkeypatch):
    from rich.console import Console
    from perf_benchmark.app import live_tui

    monkeypatch.setattr(live_tui, "time", SimpleNamespace(time=lambda: gpu_feed.now[0]))
    gpu_feed.add(labels={"instance": "host", "gpu": "0"})
    for card in ("0", "1"):
        for metric, value in (("npu_chip_info_utilization", 0), ("npu_chip_info_hbm_used_memory", 3210),
                              ("npu_chip_info_power", 44.5)):
            gpu_feed.series.append({"metric": metric, "value": value, "stamp": gpu_feed.now[0],
                                    "labels": {"instance": "host", "id": card, "vdie_id": "uuid-" + card}})
    result = await gpu_feed.sample()
    assert len(result["devices"]) == 3
    cards = {device["id"]: device for device in result["devices"] if "id" in device}
    assert set(cards) == {"0", "1"}
    for card, device in cards.items():
        assert device["uuid"] == "uuid-" + card
        assert {name: field["value"] for name, field in device["fields"].items()} == {
            "ai_core_percent": 0, "hbm_used_mb": 3210, "power_watts": 44.5}
    console = Console(record=True, width=180)
    console.print(live_tui.render(gpu_feed.snapshot.view(), show_gpu=True))
    output = console.export_text()
    assert "host · NPU 0" in output and "host · NPU 1" in output and "host · GPU 0" in output
    assert "3210 MB" in output


async def test_shared_gpu_query_uses_bound_targets_and_retains_device_identity(gpu_feed):
    for target, value in (("lab.a", 11), ("lab-b", 22)):
        gpu_feed.add(value=value, labels={"instance": "a:9400", "gpu": "0", "job": "gpu-shared",
                                           "gpu_target_id": target, "UUID": "gpu-1"})
    gpu_feed.add(value=99, labels={"instance": "other:9400", "gpu": "0", "job": "gpu-shared",
                                   "gpu_target_id": "not-bound"})
    gpu = await gpu_feed.sample(shared_gpu=("lab.a", "lab-b"))
    assert gpu["scope"] == "shared_device" and gpu["state"] == "available"
    assert {device["gpu_target_id"]: device["fields"]["utilization"]["value"]
            for device in gpu["devices"]} == {"lab.a": 11, "lab-b": 22}
    assert gpu["reasons"] == {"invalid_identity": 1}
    expression = gpu_feed.requests[0]["query"]
    assert 'job="gpu-shared"' in expression and "gpu_target_id=~" in expression
    assert "benchmark_run_id" not in expression and "observer_replay" not in expression


async def test_shared_gpu_id_on_multiple_exporters_rejects_all_conflicting_values(gpu_feed):
    for instance, gpu in (("a:9400", "0"), ("b:9400", "1")):
        gpu_feed.add(labels={"instance": instance, "gpu": gpu, "job": "gpu-shared", "gpu_target_id": "lab"})
    result = await gpu_feed.sample(shared_gpu=("lab",))
    assert result["scope"] == "shared_device" and result["state"] == "unavailable"
    assert len(result["devices"]) == 2
    for device in result["devices"]:
        assert all(field["reason"] == "invalid_identity" and field["value"] is None
                   for field in device["fields"].values())


async def test_gpu_uuid_is_optional_per_field_and_missing_fields_stay_unknown(gpu_feed):
    gpu_feed.add(labels={"instance": "a:9400", "gpu": "00", "UUID": "gpu-a"})
    gpu_feed.add("memory_mib", 128, labels={"instance": "a:9400", "gpu": "00"})
    gpu = await gpu_feed.sample()
    assert len(gpu["devices"]) == 1
    device = gpu["devices"][0]
    assert (device["gpu"], device["uuid"]) == ("00", "gpu-a")
    assert device["fields"]["memory_mib"]["value"] == 128
    assert device["fields"]["power_watts"]["availability"] == "unknown"
    assert device["fields"]["power_watts"]["value"] is None


async def test_conflicting_uuid_invalidates_the_device(gpu_feed):
    gpu_feed.add(labels={"instance": "a:9400", "gpu": "0", "UUID": "gpu-a"})
    gpu_feed.add("memory_mib", labels={"instance": "a:9400", "gpu": "0", "UUID": "gpu-b"})
    gpu = await gpu_feed.sample()
    assert gpu["state"] == "unavailable"
    for field in gpu["devices"][0]["fields"].values():
        assert field["reason"] == "invalid_identity" and field["value"] is None


@pytest.mark.parametrize("extra", [{}, {"pod": "other"}])
async def test_duplicate_gpu_series_are_not_merged_even_with_equal_values(gpu_feed, extra):
    gpu_feed.add()
    gpu_feed.add(labels={"instance": "a:9400", "gpu": "0", **extra})
    gpu = await gpu_feed.sample()
    field = gpu["devices"][0]["fields"]["utilization"]
    assert field["reason"] == "duplicate_series" and field["value"] is None


@pytest.mark.parametrize("labels", [{"gpu": "0"}, {"instance": "a:9400"}, {"instance": " ", "gpu": "0"}])
async def test_gpu_requires_instance_and_device_number(gpu_feed, labels):
    gpu_feed.add(labels=labels)
    gpu = await gpu_feed.sample()
    assert gpu == {"state": "unavailable", "devices": [], "reasons": {"invalid_identity": 1}}


@pytest.mark.parametrize("label", ["GPU_I_ID", "GPU_CI_ID", "GPU_I_PROFILE"])
async def test_mig_scope_does_not_collide_with_a_board_sample(gpu_feed, label):
    gpu_feed.add(value=11)
    gpu_feed.add(value=99, labels={"instance": "a:9400", "gpu": "0", label: "1"})
    gpu = await gpu_feed.sample()
    assert len(gpu["devices"]) == 1
    assert gpu["devices"][0]["fields"]["utilization"]["value"] == 11
    assert gpu["reasons"] == {"unsupported_scope": 1}


async def test_gpu_fields_keep_independent_age_and_removed_values_disappear(gpu_feed):
    gpu_feed.add(age=1)
    gpu_feed.add("memory_mib", 128, age=20)
    gpu = await gpu_feed.sample()
    fields = gpu["devices"][0]["fields"]
    assert fields["utilization"]["availability"] == "available"
    assert fields["memory_mib"]["availability"] == "stale"
    assert fields["power_watts"]["availability"] == "unknown"
    gpu_feed.series.pop(0)
    gpu = await gpu_feed.sample()
    assert gpu["devices"][0]["fields"]["utilization"]["value"] is None
    assert gpu["state"] == "stale"


async def test_gpu_does_not_pair_different_source_labels(gpu_feed):
    item = gpu_feed.add()
    item["time_labels"] = {**item["labels"], "pod": "other"}
    gpu = await gpu_feed.sample()
    field = gpu["devices"][0]["fields"]["utilization"]
    assert field["reason"] == "unmatched_sample" and field["value"] is None


@pytest.mark.parametrize("bindings", [(), ("lab",)])
async def test_gpu_loop_reuses_and_closes_one_client_on_cancellation(monkeypatch, bindings):
    import asyncio
    import perf_benchmark.app.observe as module
    clients, closed, calls = [], [], []

    class Client:
        def __init__(self, **kwargs):
            self.connector = kwargs["connector"]
            assert self.connector.limit == self.connector.limit_per_host == 1
            assert isinstance(kwargs["cookie_jar"], module.DummyCookieJar)
            clients.append(self)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            await self.connector.close()
            closed.append(self)

    async def sample(_snapshot, _run, _url, client, *, shared_gpu=()):
        calls.append(client)
        assert shared_gpu == bindings

    async def delay(_seconds):
        if len(calls) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(module, "ClientSession", Client)
    monkeypatch.setattr(module, "_gpu_samples", sample)
    monkeypatch.setattr(module.asyncio, "sleep", delay)
    with pytest.raises(asyncio.CancelledError):
        await _gpu_loop(LiveSnapshot(), "run", "http://fixture", shared_gpu=bindings)
    assert len(clients) == 1 and calls == clients * 2 and closed == clients


def test_resource_view_marks_old_samples_without_mutating_the_published_batch(monkeypatch):
    import perf_benchmark.integrations.observation_export as module
    monkeypatch.setattr(module, "time", lambda: 1000)
    snapshot = LiveSnapshot()
    snapshot.resource_sample({"sample_started_at_ms": 995_000, "sample_finished_at_ms": 1_000_000,
        "groups": {"benchmark": {"membership": "known", "expected_processes": 1, "metrics": {
            "rss_bytes": {"value": 100, "availability": "available", "reasons": [], "observed_processes": 1}}}}})
    view = snapshot.view()
    assert view["resources"]["groups"]["benchmark"]["metrics"]["rss_bytes"]["availability"] == "stale"
    assert snapshot.resources["groups"]["benchmark"]["metrics"]["rss_bytes"]["availability"] == "available"
    view["resources"]["groups"]["benchmark"]["metrics"]["rss_bytes"]["reasons"].append("changed")
    assert snapshot.resources["groups"]["benchmark"]["metrics"]["rss_bytes"]["reasons"] == []


@pytest.mark.parametrize("started,finished", [(1_001_000, 1_001_010), (999_000, 998_000)])
def test_resource_view_rejects_future_or_reversed_wall_clock_intervals(monkeypatch, started, finished):
    import perf_benchmark.integrations.observation_export as module
    monkeypatch.setattr(module, "time", lambda: 1000)
    snapshot = LiveSnapshot()
    snapshot.resource_sample({"sample_started_at_ms": started, "sample_finished_at_ms": finished,
        "groups": {"benchmark": {"membership": "known", "expected_processes": 1, "metrics": {
            "rss_bytes": {"value": 100, "availability": "available", "reasons": [], "observed_processes": 1}}}}})
    metric = snapshot.view()["resources"]["groups"]["benchmark"]["metrics"]["rss_bytes"]
    assert metric["availability"] == "unavailable" and metric["value"] is None
    assert metric["reasons"] == ["clock_inconsistent"]


async def test_gpu_view_rejects_future_samples_after_a_wall_clock_step(gpu_feed):
    gpu_feed.add(age=0)
    await gpu_feed.sample()
    gpu_feed.now[0] -= 1
    field = gpu_feed.snapshot.view()["gpu"]["devices"][0]["fields"]["utilization"]
    assert field["availability"] == "unavailable" and field["value"] is None
    assert field["reason"] == "clock_inconsistent"
