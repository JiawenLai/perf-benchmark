"""HTTP contract tests and an explicit, real Prometheus v3.2.1 check.

Run the engine checks separately (Docker and the pinned image must exist):
    uv run python tests/observation/test_diagnostic_prometheus.py --output /tmp/prometheus-check.json

Ordinary pytest does not start Docker. The explicit check fails on missing
prerequisites; it never skips a check or substitutes a simulated query engine.
"""

import argparse
import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import subprocess
import tempfile
import time

import aiohttp
from aiohttp import web
import pytest
from perf_benchmark.integrations.diagnostic_queries import (
    MetricQuery,
    PROJECTION,
    read_instant_samples,
    read_range_samples,
)


RESOURCE = 'perf_benchmark_resource{process="benchmark",metric="cpu_percent"}'
SOURCE_TIME = 'perf_benchmark_resource_sample_unixtime{process="benchmark",metric="cpu_percent"}'
AVAILABLE = 'perf_benchmark_resource_available{process="benchmark",metric="cpu_percent"}'
CPU = MetricQuery("perf_benchmark_resource", RESOURCE, SOURCE_TIME, AVAILABLE)
GPU = MetricQuery("DCGM_FI_DEV_GPU_UTIL", "DCGM_FI_DEV_GPU_UTIL")


@asynccontextmanager
async def http_server(handler, host="127.0.0.1"):
    application = web.Application()
    application.router.add_get("/{path:.*}", handler)
    runner = web.AppRunner(application)
    await runner.setup()
    try:
        site = web.TCPSite(runner, host, 0)
        await site.start()
        port = runner.addresses[0][1]
        yield f"http://127.0.0.1:{port}", port
    finally:
        await runner.cleanup()


@pytest.mark.parametrize("status", ["zombie", "running"])
def test_harness_preserves_signal_errors_only_for_running_groups(monkeypatch, status):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from benchmarks import observation_diagnostics as harness

    process = Mock(pid=424242)
    member = SimpleNamespace(pid=424243, status=lambda: status)
    monkeypatch.setattr(harness.psutil, "process_iter", lambda: iter([member]))
    monkeypatch.setattr(harness.os, "getpgid", lambda pid: process.pid)
    signal_group = Mock(side_effect=PermissionError("group has no signalable members"))
    monkeypatch.setattr(harness.os, "killpg", signal_group)
    if status == "running":
        with pytest.raises(PermissionError):
            harness.stop(process)
    else:
        harness.stop(process)
        signal_group.assert_not_called()
        process.wait.assert_called_once_with(timeout=5)


def test_harness_stops_descendant_after_process_group_leader_exits(tmp_path):
    import sys

    import psutil
    from benchmarks.observation_diagnostics import stop

    child = None
    with (tmp_path / "launcher.log").open("w+") as output:
        leader = subprocess.Popen(
            [sys.executable, "-c",
             "import subprocess,sys; p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); print(p.pid,flush=True)"],
            stdout=output, stderr=output, start_new_session=True,
        )
        try:
            assert leader.wait(timeout=5) == 0
            output.seek(0)
            child = psutil.Process(int(output.readline().strip()))
            stop(leader)
            child.wait(timeout=5)
        finally:
            if child is not None and child.is_running():
                child.kill()
            stop(leader)


async def test_harness_retains_samples_and_failed_round_when_target_copy_fails(tmp_path, monkeypatch):
    import io
    from types import SimpleNamespace

    from benchmarks import observation_diagnostics as harness
    from perf_benchmark.plugins.scheduler.single_turn_open_loop import (
        SingleTurnOpenLoopScheduler, validate,
    )

    args = SimpleNamespace(output=tmp_path, request_rate=100, concurrency=32, chunks=8,
                           output_rate=200, duration=20, exporter_host="127.0.0.1",
                           refresh_seconds=1, viewers=1)
    process = SimpleNamespace(pid=123, returncode=None, poll=lambda: None)
    sample = {"at_ns": 123, "unix_ns": 456, "processes": [], "errors": []}
    monkeypatch.setattr(harness.subprocess, "Popen", lambda *a, **kw: SimpleNamespace(
        stdout=io.StringIO("http://127.0.0.1:1\n")))
    monkeypatch.setattr(harness, "stop", lambda process: None)

    def spawn(stack, command, source, path):
        (path.parent / "results.db").touch()
        return process

    def fail_copy(*args, **kwargs):
        raise subprocess.CalledProcessError(1, args[0], stderr="injected target-copy failure")

    monkeypatch.setattr(harness, "spawn", spawn)
    monkeypatch.setattr(harness, "process_sample", lambda *args: sample)
    monkeypatch.setattr(harness, "run_identity", lambda path: "failure-fixture")
    monkeypatch.setattr(harness, "facts", lambda path: None)
    monkeypatch.setattr(harness.subprocess, "run", fail_copy)
    record = await harness.one_round(args, tmp_path, "candidate", 1, tmp_path / "fixture",
                                     "http://127.0.0.1:1", "container")
    directory = tmp_path / "round-01-candidate"
    assert json.loads((directory / "process-samples.json").read_text()) == [sample]
    assert json.loads((directory / "observer-samples.json").read_text()) == []
    assert json.loads((directory / "monitor-responses.json").read_text()) == []
    assert json.loads((directory / "summary.json").read_text()) == record
    assert any("CalledProcessError" in error for error in record["errors"])
    settings = json.loads((directory / "run.yaml").read_text())["pipeline"]["scheduler"]["settings"]
    requirements = next(SingleTurnOpenLoopScheduler(validate(settings)).trial_plans()).validity_requirements
    assert requirements.min_duration_s == 20
    assert requirements.max_scheduler_lag_ms == 10
    assert requirements.load_tolerance_ratio == .05


async def test_http_projection_pairs_both_resource_metrics_without_losing_source_labels():
    labels = {"job": "observer", "instance": "host:9464", "run": "one", "process": "benchmark"}
    queries = (CPU, MetricQuery("perf_benchmark_resource", RESOURCE.replace("cpu_percent", "rss_bytes"),
                               SOURCE_TIME.replace("cpu_percent", "rss_bytes"),
                               AVAILABLE.replace("cpu_percent", "rss_bytes")))
    requests = []

    async def respond(request):
        requests.append(dict(request.query))
        result = []
        for metric, value in (("cpu_percent", "0"), ("rss_bytes", "4096")):
            identity = {**labels, "metric": metric}
            result.extend((
                {"metric": {**identity, "__name__": "perf_benchmark_resource", PROJECTION: "perf_benchmark_resource:value"}, "value": [100, value]},
                {"metric": {**identity, PROJECTION: "perf_benchmark_resource:stamp"}, "value": [100, "99"]},
            ))
        return web.json_response({"status": "success", "data": {"resultType": "vector", "result": result}})

    async with http_server(respond) as (url, _), aiohttp.ClientSession() as client:
        rows = await read_instant_samples(client, url, queries, at_ms=100_000)
    assert len(requests) == 1
    assert len(rows) == 2
    for row in rows:
        assert row["metric"] == "perf_benchmark_resource"
        assert all(row["labels"][key] == value for key, value in labels.items())
        assert row["points"] == [{"evaluated_at_ms": 100_000,
                                  "value": 0.0 if row["labels"]["metric"] == "cpu_percent" else 4096.0,
                                  "sample_at_ms": 99_000, "availability": "available", "reason": None}]


async def test_http_range_does_not_relabel_repeated_source_sample_as_new_samples():
    async def respond(request):
        return web.json_response({"status": "success", "data": {"resultType": "matrix", "result": [
            {"metric": {"__name__": GPU.name, PROJECTION: GPU.name + ":value", "instance": "a", "UUID": "gpu-1"},
             "values": [[100, "7"], [105, "7"], [110, "7"]]},
            {"metric": {PROJECTION: GPU.name + ":stamp", "instance": "a", "UUID": "gpu-1"},
             "values": [[100, "99"], [105, "99"], [110, "99"]]},
        ]}})

    async with http_server(respond) as (url, _), aiohttp.ClientSession() as client:
        rows = await read_range_samples(client, url, [GPU], start_ms=100_000, end_ms=110_000, step_ms=5_000)
    assert [point["evaluated_at_ms"] for point in rows[0]["points"]] == [100_000, 105_000, 110_000]
    assert {point["sample_at_ms"] for point in rows[0]["points"]} == {99_000}


async def test_http_available_filter_missing_value_preserves_unavailable_sample():
    async def respond(request):
        return web.json_response({"status": "success", "data": {"resultType": "vector", "result": [
            {"metric": {PROJECTION: CPU.name + ":stamp", "process": "benchmark", "metric": "cpu_percent"},
             "value": [100, "99"]},
        ]}})

    async with http_server(respond) as (url, _), aiohttp.ClientSession() as client:
        row, = await read_instant_samples(client, url, [CPU], at_ms=100_000)
    assert row["points"] == [{"evaluated_at_ms": 100_000, "value": None, "sample_at_ms": 99_000,
                              "availability": "unavailable", "reason": "unmatched_sample"}]


@pytest.mark.parametrize("value,stamp,reason", [
    ("NaN", "99", "invalid_value"), ("+Inf", "99", "invalid_value"),
    ("7", "NaN", "invalid_value"), ("7", "101", "clock_inconsistent"),
    ("7", "1e308", "invalid_value"),
])
async def test_http_nonfinite_or_future_sample_is_unavailable(value, stamp, reason):
    async def respond(request):
        return web.json_response({"status": "success", "data": {"resultType": "vector", "result": [
            {"metric": {"__name__": GPU.name, PROJECTION: GPU.name + ":value"}, "value": [100, value]},
            {"metric": {PROJECTION: GPU.name + ":stamp"}, "value": [100, stamp]},
        ]}})

    async with http_server(respond) as (url, _), aiohttp.ClientSession() as client:
        row, = await read_instant_samples(client, url, [GPU], at_ms=100_000)
    assert row["points"][0]["availability"] == "unavailable"
    assert row["points"][0]["value"] is None
    assert row["points"][0]["reason"] == reason


async def test_http_duplicate_projection_is_unavailable_and_long_labels_remain_distinct():
    names = ["x" * 180 + "a", "x" * 180 + "b"]
    result = []
    for name in names:
        result.extend((
            {"metric": {"__name__": GPU.name, PROJECTION: GPU.name + ":value", "instance": name}, "value": [100, "7"]},
            {"metric": {PROJECTION: GPU.name + ":stamp", "instance": name}, "value": [100, "99"]},
        ))
    result.append(result[0])

    async def respond(request):
        return web.json_response({"status": "success", "data": {"resultType": "vector", "result": result}})

    async with http_server(respond) as (url, _), aiohttp.ClientSession() as client:
        rows = await read_instant_samples(client, url, [GPU], at_ms=100_000)
    assert {row["labels"]["instance"] for row in rows} == set(names)
    assert [row["points"][0]["reason"] for row in rows] == ["duplicate_series", None]


@pytest.mark.parametrize("data", [
    {"resultType": "scalar", "result": []},
    {"resultType": "vector", "result": [{"metric": {"__name__": GPU.name, PROJECTION: GPU.name + ":stamp"},
                                          "value": [100, "7"]}]},
    {"resultType": "vector", "result": [{"metric": {"__name__": GPU.name, PROJECTION: GPU.name + ":value"}, "value": [101, "7"]}]},
    {"resultType": "vector", "result": [{"metric": {"__name__": GPU.name, PROJECTION: GPU.name + ":value"}, "value": [1e308, "7"]}]},
    {"resultType": "vector", "result": [{"metric": {"__name__": GPU.name, PROJECTION: GPU.name + ":value", "instance": 7},
                                          "value": [100, "7"]}]},
])
async def test_http_invalid_type_grid_or_reserved_label_is_rejected(data):
    async def respond(request):
        return web.json_response({"status": "success", "data": data})

    async with http_server(respond) as (url, _), aiohttp.ClientSession() as client:
        with pytest.raises(ValueError):
            await read_instant_samples(client, url, [GPU], at_ms=100_000)


async def test_http_excessive_response_points_and_query_grid_are_rejected():
    requests = []

    async def respond(request):
        requests.append(request.path)
        return web.json_response({"status": "success", "data": {"resultType": "matrix", "result": [
            {"metric": {"__name__": GPU.name, PROJECTION: GPU.name + ":value"}, "values": [[100 + i, "7"] for i in range(61)]},
        ]}})

    async with http_server(respond) as (url, _), aiohttp.ClientSession() as client:
        with pytest.raises(ValueError, match="range"):
            await read_range_samples(client, url, [GPU], start_ms=100_000, end_ms=160_000, step_ms=1_000)
        assert requests == []
        with pytest.raises(ValueError, match="point limit"):
            await read_range_samples(client, url, [GPU], start_ms=100_000, end_ms=159_000, step_ms=1_000)


async def test_sparse_high_cardinality_response_does_not_expand_each_series_to_the_grid():
    async def respond(request):
        result = [{"metric": {"__name__": GPU.name, PROJECTION: GPU.name + ":value", "instance": f"host-{i}"}, "values": [[100, "7"]]}
                  for i in range(1000)]
        return web.json_response({"status": "success", "data": {"resultType": "matrix", "result": result}})

    async with http_server(respond) as (url, _), aiohttp.ClientSession() as client:
        rows = await read_range_samples(client, url, [GPU], start_ms=100_000, end_ms=159_000, step_ms=1_000)
    assert len(rows) == 1000
    assert sum(len(row["points"]) for row in rows) == 1000
    assert all(row["points"][0]["reason"] == "unmatched_sample" for row in rows)


async def run_pinned_prometheus_checks(output: Path, exporter_host="host.docker.internal"):
    """Retain raw engine responses and assert actual selector/time semantics."""
    if output.exists():
        raise ValueError("output exists; use a fresh evidence path")
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {"image": "prom/prometheus:v3.2.1", "queries": [], "checks": [], "status": "running"}
    state = {"generation": 1, "value": 42, "available": 1, "target_up": True, "gpu_present": True,
             "source_ms": round(time.time() * 1000) - 8_000,
             "gpu_ms": round(time.time() * 1000) - 10_000}
    gpu_values = {"DCGM_FI_DEV_GPU_UTIL": 7, "DCGM_FI_DEV_FB_USED": 11, "DCGM_FI_DEV_POWER_USAGE": 19}
    service_values = {"vllm:num_requests_running": 2, "vllm:num_requests_waiting": 3,
                      "sglang:num_running_reqs": 4, "sglang:num_queue_reqs": 5}
    resource_values = {(process, metric): (42 if (process, metric) == ("benchmark", "cpu_percent")
                       else (index + 1) * (10 if metric == "cpu_percent" else 4096))
                       for index, process in enumerate(("benchmark", "workers", "benchmark_total", "observer"))
                       for metric in ("cpu_percent", "rss_bytes")}
    container = None

    async def exporter(request):
        if not state["target_up"]:
            return web.Response(status=503, text="fixture target stopped")
        identity = '{process="benchmark",metric="cpu_percent"}'
        lines = [
            f'fixture_generation {state["generation"]}',
            f'perf_benchmark_resource{identity} {state["value"]}',
            f'perf_benchmark_resource_sample_unixtime{identity} {state["source_ms"] / 1000}',
            f'perf_benchmark_resource_available{identity} {state["available"]}',
            (f'DCGM_FI_DEV_GPU_UTIL{{UUID="gpu-1",Hostname="host-a",gpu="0"}} 7 {state["gpu_ms"]}'
             if state["gpu_present"] else ""),
        ]
        for name, value in gpu_values.items():
            if name != GPU.name:
                lines.append(f'{name}{{UUID="gpu-1",Hostname="host-a",gpu="0"}} {value} {state["gpu_ms"]}')
        lines.extend(f'{name}{{model_name="fixture-model"}} {value} {state["gpu_ms"]}'
                     for name, value in service_values.items())
        for (process, metric), value in resource_values.items():
            if (process, metric) == ("benchmark", "cpu_percent"):
                continue
            labels = f'{{process="{process}",metric="{metric}"}}'
            lines.extend((f'perf_benchmark_resource{labels} {value}',
                          f'perf_benchmark_resource_sample_unixtime{labels} {state["source_ms"] / 1000}',
                          f'perf_benchmark_resource_available{labels} 1'))
        return web.Response(text="\n".join([*lines, ""]), content_type="text/plain")

    second_sample_ms = state["gpu_ms"]

    async def second_exporter(request):
        return web.Response(text=f'DCGM_FI_DEV_GPU_UTIL{{UUID="gpu-2",Hostname="host-b",gpu="0"}} 9 {second_sample_ms}\n',
                            content_type="text/plain")

    try:
        with tempfile.TemporaryDirectory(prefix="diagnostic-prometheus-") as directory:
            async with http_server(exporter, "0.0.0.0") as (_, exporter_port), \
                    http_server(second_exporter, "0.0.0.0") as (_, second_port):
                config = Path(directory) / "prometheus.yml"
                config.write_text("global:\n  scrape_interval: 1s\n  scrape_timeout: 900ms\n"
                                  "scrape_configs:\n  - job_name: diagnostic-fixture\n"
                                  "    track_timestamps_staleness: true\n"
                                  "    static_configs:\n"
                                  f"      - targets: ['{exporter_host}:{exporter_port}', '{exporter_host}:{second_port}']\n")
                started = subprocess.run([
                    "docker", "create", "--rm", "--pull=never", "-p", "127.0.0.1::9090",
                    report["image"], "--config.file=/etc/prometheus/prometheus.yml",
                    "--storage.tsdb.retention.time=2h", "--log.level=warn",
                ], check=True, capture_output=True, text=True)
                container = started.stdout.strip()
                subprocess.run(["docker", "cp", str(config), container + ":/etc/prometheus/prometheus.yml"],
                               check=True, capture_output=True, text=True)
                subprocess.run(["docker", "start", container], check=True, capture_output=True, text=True)
                address = subprocess.check_output(["docker", "port", container, "9090/tcp"], text=True).strip()
                base = "http://" + address
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as client:
                    async def query(expression, at_ms=None):
                        params = {"query": expression}
                        if at_ms is not None:
                            params["time"] = at_ms / 1000
                        async with client.get(base + "/api/v1/query", params=params) as response:
                            response.raise_for_status()
                            data = await response.json()
                        report["queries"].append({"params": params, "response": data})
                        assert data["status"] == "success", data
                        return data["data"]["result"]

                    async def wait_generation(generation):
                        deadline = time.monotonic() + 20
                        last = None
                        while time.monotonic() < deadline:
                            try:
                                result = await query("fixture_generation")
                                if result and float(result[0]["value"][1]) == generation:
                                    return round(float(result[0]["value"][0]) * 1000)
                                last = result
                            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                                last = type(exc).__name__
                            await asyncio.sleep(.1)
                        async with client.get(base + "/api/v1/targets") as response:
                            report["targets_on_failure"] = await response.json()
                        raise AssertionError(f"Prometheus did not scrape generation {generation}: {last}")

                    at_ms = await wait_generation(1)
                    deadline = time.monotonic() + 20
                    while time.monotonic() < deadline:
                        ready = await query("DCGM_FI_DEV_GPU_UTIL")
                        if len(ready) == 2:
                            at_ms = round(float(ready[0]["value"][0]) * 1000)
                            break
                        await asyncio.sleep(.1)
                    else:
                        raise AssertionError("both independent GPU targets must be scraped before evaluation")
                    async with client.get(base + "/api/v1/status/buildinfo") as response:
                        report["buildinfo"] = await response.json()
                    assert report["buildinfo"]["data"]["version"] == "3.2.1"
                    report["query_clock_basis"] = "Prometheus generation query evaluation time"
                    raw = await query("timestamp(DCGM_FI_DEV_GPU_UTIL)", at_ms)
                    wrapped = await query('timestamp(label_replace(DCGM_FI_DEV_GPU_UTIL, "saved", "gpu", "", ""))', at_ms)
                    assert {round(float(item["value"][1]) * 1000) for item in raw} == {state["gpu_ms"]}
                    assert {round(float(item["value"][1]) * 1000) for item in wrapped} == {at_ms}
                    assert all("__name__" not in item["metric"] for item in raw)
                    report["checks"].append("bare selector timestamp differs from label_replace-first evaluation time")

                    rows = await read_instant_samples(client, base, [GPU, CPU], at_ms=at_ms)
                    report["combined_instant"] = rows
                    gpu_rows = [row for row in rows if row["metric"] == GPU.name]
                    assert len(gpu_rows) == 2
                    assert {row["labels"]["UUID"] for row in gpu_rows} == {"gpu-1", "gpu-2"}
                    assert len({row["labels"]["instance"] for row in gpu_rows}) == 2
                    assert {row["labels"]["gpu"] for row in gpu_rows} == {"0"}
                    assert {point["sample_at_ms"] for row in gpu_rows for point in row["points"]} == {state["gpu_ms"]}
                    assert all(point["availability"] == "available" for row in rows for point in row["points"])
                    cpu_row, = [row for row in rows if row["metric"] == CPU.name]
                    assert cpu_row["points"][0]["sample_at_ms"] == state["source_ms"]
                    assert cpu_row["points"][0]["value"] == 42
                    report["checks"].append("combined projection preserves two actual target instances with GPU 0 and explicit collector time")

                    all_queries = [*(MetricQuery(name, name) for name in (*gpu_values, *service_values)),
                                   *(MetricQuery("perf_benchmark_resource",
                                       f'perf_benchmark_resource{{process="{process}",metric="{metric}"}}',
                                       f'perf_benchmark_resource_sample_unixtime{{process="{process}",metric="{metric}"}}',
                                       f'perf_benchmark_resource_available{{process="{process}",metric="{metric}"}}')
                                     for process, metric in resource_values)]
                    all_rows = await read_instant_samples(client, base, all_queries, at_ms=at_ms)
                    report["same_labels_all_metric_instant"] = all_rows
                    assert len(all_rows) == 16
                    for row in all_rows:
                        point, = row["points"]
                        if row["metric"] == "perf_benchmark_resource":
                            expected = resource_values[row["labels"]["process"], row["labels"]["metric"]]
                            stamp = state["source_ms"]
                        else:
                            expected = (9 if row["labels"].get("UUID") == "gpu-2" else
                                        {**gpu_values, **service_values}[row["metric"]])
                            stamp = state["gpu_ms"]
                        assert point == {"evaluated_at_ms": at_ms, "value": expected, "sample_at_ms": stamp,
                                         "availability": "available", "reason": None}
                        assert PROJECTION not in row["labels"]
                    report["checks"].append("three GPU and four service metrics with identical business labels retain every value and timestamp")
                    report["checks"].append("four process groups retain both CPU and RSS under one raw metric name")
                    all_ranges = await read_range_samples(client, base, all_queries, start_ms=at_ms - 1000,
                                                          end_ms=at_ms, step_ms=1000)
                    report["same_labels_all_metric_range"] = all_ranges
                    assert len(all_ranges) == 16
                    expected_rows = {(row["metric"], tuple(sorted(row["labels"].items()))): row["points"][0]
                                     for row in all_rows}
                    for row in all_ranges:
                        expected = expected_rows[row["metric"], tuple(sorted(row["labels"].items()))]
                        for point in row["points"]:
                            assert point == {**expected, "evaluated_at_ms": point["evaluated_at_ms"]}
                    report["checks"].append("matrix projection also retains every same-label metric value and timestamp")

                    ranges = await read_range_samples(client, base, [GPU], start_ms=at_ms - 4_000,
                                                      end_ms=at_ms, step_ms=1_000)
                    report["combined_range"] = ranges
                    assert len(ranges) == 2
                    assert all(point["sample_at_ms"] == state["gpu_ms"] for row in ranges for point in row["points"])
                    assert all(point["availability"] == "available" for row in ranges for point in row["points"])
                    report["checks"].append("range evaluation repeats source sample time without inventing new samples")

                    scrape = await query(f"timestamp({RESOURCE})", at_ms)
                    assert at_ms - round(float(scrape[0]["value"][1]) * 1000) < 2_000
                    assert at_ms - cpu_row["points"][0]["sample_at_ms"] > 4_000
                    assert (await query("up", at_ms))[0]["value"][1] == "1"
                    report["checks"].append("live scraper cannot refresh the stalled collector timestamp")

                    # This sample arrives later but belongs before an already evaluated tick.
                    state.update(generation=2, gpu_ms=at_ms - 1_000)
                    await wait_generation(2)
                    late = await read_instant_samples(client, base, [GPU], at_ms=at_ms)
                    first, = [row for row in late if row["labels"]["UUID"] == "gpu-1"]
                    assert first["points"][0]["sample_at_ms"] == at_ms - 1_000
                    assert first["points"][0]["evaluated_at_ms"] == at_ms
                    report["late_sample_same_evaluation_tick"] = late
                    report["checks"].append("a later-arriving source sample changes the same fixed evaluation tick")

                    state.update(generation=3, gpu_present=False)
                    missing_at = await wait_generation(3)
                    missing = await read_instant_samples(client, base, [GPU], at_ms=missing_at)
                    assert {row["labels"]["UUID"] for row in missing} == {"gpu-2"}
                    report["missing_field"] = missing
                    state.update(generation=4, gpu_present=True, gpu_ms=missing_at + 1)
                    restored_at = await wait_generation(4)
                    restored = await read_instant_samples(client, base, [GPU], at_ms=restored_at)
                    assert {row["labels"]["UUID"] for row in restored} == {"gpu-1", "gpu-2"}
                    report["field_recovered"] = restored
                    report["checks"].append("missing field becomes absent and recovers without borrowing the previous source sample")

                    state["target_up"] = False
                    deadline = time.monotonic() + 20
                    down_at = None
                    while time.monotonic() < deadline:
                        up = await query(f'up{{instance="{exporter_host}:{exporter_port}"}}')
                        if up and up[0]["value"][1] == "0":
                            down_at = round(float(up[0]["value"][0]) * 1000)
                            break
                        await asyncio.sleep(.1)
                    assert down_at is not None, "target failure was not observed"
                    down = await read_instant_samples(client, base, [GPU, CPU], at_ms=down_at)
                    assert len(down) == 1 and down[0]["labels"]["UUID"] == "gpu-2"
                    state.update(generation=5, target_up=True, gpu_ms=down_at + 1)
                    recovered_at = await wait_generation(5)
                    recovered = await read_instant_samples(client, base, [GPU, CPU], at_ms=recovered_at)
                    assert len(recovered) == 3
                    report.update(target_down=down, target_recovered=recovered)
                    report["checks"].append("failed scrape target removes only its series and recovery restores them")

                    # Keep the old raw value intentionally: availability must suppress it.
                    state.update(generation=6, available=0, source_ms=round(time.time() * 1000))
                    unavailable_ms = await wait_generation(6)
                    assert float((await query(RESOURCE, unavailable_ms))[0]["value"][1]) == 42
                    row, = await read_instant_samples(client, base, [CPU], at_ms=unavailable_ms)
                    report["unavailable_with_old_raw_value"] = row
                    assert row["points"][0]["availability"] == "unavailable"
                    assert row["points"][0]["value"] is None
                    assert row["points"][0]["sample_at_ms"] == state["source_ms"]
                    report["checks"].append("availability zero suppresses an old raw value with a current source timestamp")
                    report["status"] = "passed"
    except BaseException as exc:
        report["status"] = "failed"
        report["error"] = f"{type(exc).__name__}: {exc}"
        if isinstance(exc, subprocess.CalledProcessError):
            report["subprocess_output"] = {"stdout": exc.stdout, "stderr": exc.stderr}
        raise
    finally:
        if container is not None:
            logs = subprocess.run(["docker", "logs", container], capture_output=True, text=True)
            report["prometheus_logs"] = logs.stdout + logs.stderr
            stopped = subprocess.run(["docker", "stop", "--time=2", container], capture_output=True, text=True)
            report["cleanup_exit_code"] = stopped.returncode
        output.write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--exporter-host", default="host.docker.internal",
                        help="Docker-visible host; Colima uses host.lima.internal")
    arguments = parser.parse_args()
    evidence = asyncio.run(run_pinned_prometheus_checks(arguments.output, arguments.exporter_host))
    print(json.dumps({"status": evidence["status"], "checks": len(evidence["checks"]),
                      "evidence": str(arguments.output.resolve())}))
