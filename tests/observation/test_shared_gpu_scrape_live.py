"""Opt-in experiment for sharing one GPU scrape across Run windows.

PERF_BENCHMARK_SHARED_GPU_EVIDENCE=/tmp/shared-gpu.json \
    uv run --extra observation pytest tests/observation/test_shared_gpu_scrape_live.py

This exercises the shipped direct scrape configuration with a mock GPU exporter.
Persisted Run fixtures exercise the real results service against Prometheus.
Use -k stored_scrape_failure to run only the deterministic coverage regression.
Its evidence uses the same output stem with ".coverage.json" appended.
"""

import asyncio
from dataclasses import asdict
import json
import os
from pathlib import Path
import time
from uuid import uuid4

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

from perf_benchmark.app.observe import discovery_targets
from perf_benchmark.app.results import create_app
from perf_benchmark.app.results.monitor import _queries
from perf_benchmark.core.models import Run
from perf_benchmark.core.observation import ObservationSettings
from perf_benchmark.integrations.diagnostic_queries import MetricQuery, read_range_samples, shared_gpu_matchers
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
from perf_benchmark.runtime.observation_discovery import DiscoveryRegistration
from tests.observation.test_direct_scrape_live import CONFIG, PROMETHEUS, PUBLISH, PUBLISHER, docker, wait_for
from tests.observation.test_results_service import iso


EVIDENCE_PATH = os.environ.get("PERF_BENCHMARK_SHARED_GPU_EVIDENCE")
RUNS = ("run-probe-a", "run-probe-b")
METRIC = "DCGM_FI_DEV_GPU_UTIL"
WINDOW_SECONDS = 20
EXPORTER_HOST = "host.docker.internal"
TARGET_ID = "dcgm.lab-1"
SPOOFED_ID = "spoofed"


def scoped_selector(run_id):
    return f'benchmark_run_id="{run_id}",observer_replay="0"'


def identity(row):
    return {key: row["labels"][key] for key in ("instance", "gpu", "UUID")}


def within_window(rows, start, end):
    return [{**row, "points": [
        point for point in row["points"]
        if point["availability"] == "available" and start <= point["sample_at_ms"] <= end
    ]} for row in rows]


def source_times(rows):
    return sorted({point["sample_at_ms"] for row in rows for point in row["points"]})


async def persist_run(root, stage_context, run_id, targets, start, end):
    run = Run(id=run_id, name=run_id, status="succeeded", created_at=iso(start),
              started_at=iso(start), finished_at=iso(end))
    settings = ObservationSettings.parse({"targets": targets, "discovery_dir": str(root / "targets")})
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(root / f"{run_id}.db")}),
                                     run, stage_context("saver", run=run))
    try:
        await sink.write_run_measurement("observation", {"settings": asdict(settings)})
        await sink.flush()
    finally:
        await sink.close()


async def check_workbench(root, stage_context, base, report, windows, warm_start, warm_end):
    root.mkdir()
    bindings = {
        RUNS[0]: (TARGET_ID, *windows[0]),
        RUNS[1]: (TARGET_ID, *windows[1]),
        "run-probe-short": (TARGET_ID, warm_start, warm_end),
        "run-probe-unbound": (SPOOFED_ID, *windows[0]),
    }
    for run_id, (target_id, start, end) in bindings.items():
        await persist_run(root, stage_context, run_id, {"shared_gpu": [target_id]}, start, end)
    evidence = report["workbench"] = {}
    async with TestClient(TestServer(create_app(root, prometheus_url=base))) as workbench:
        for run_id, (target_id, start, end) in bindings.items():
            prefix = f"/api/runs/{run_id}"
            observed = evidence[run_id] = {}
            for operation in ("monitor", "coverage", "targets"):
                # Explicitly extend the short viewport across the preceding source sample.
                params = {"from": start - 1000, "to": end} if run_id == "run-probe-short" and operation != "targets" else {}
                response = await workbench.get(f"{prefix}/{operation}", params=params)
                assert response.status == 200, await response.text()
                observed[operation] = await response.json()
            gpu = next(item for item in observed["monitor"]["items"] if item["group"] == "gpu")
            coverage = next(item for item in observed["coverage"]["items"] if item["source"] == "DCGM")
            assert gpu["scope"] == coverage["scope"] == "shared_device"
            assert {"kind": "gpu", "scope": "shared_device", "gpu_target_id": target_id} in observed["targets"]["items"]
            if run_id in RUNS:
                assert coverage["state"] == "采集正常"
                rows = gpu["series"]
                assert len(rows) == 1 and rows[0]["identity"]["gpu_target_id"] == TARGET_ID
                points = {point["sample_at_ms"] for point in rows[0]["points"] if point["availability"] == "available"}
                assert points and all(start <= sample <= end for sample in points)
                observed["available_source_times_ms"] = sorted(points)
            else:
                assert coverage["state"] == "无样本"
                assert not any(point["availability"] == "available" for row in gpu["series"] for point in row["points"])
                if run_id == "run-probe-short":
                    assert any(point["reason"] == "outside_window" for row in gpu["series"] for point in row["points"])
    a, b = (set(evidence[run_id]["available_source_times_ms"]) for run_id in RUNS)
    assert a != b and a & b


@pytest.mark.skipif(not EVIDENCE_PATH, reason="set PERF_BENCHMARK_SHARED_GPU_EVIDENCE to run Docker experiment")
async def test_shared_gpu_scrape_and_run_windows(tmp_path, stage_context):
    output = Path(EVIDENCE_PATH)
    assert not output.exists(), "use a fresh evidence output"
    output.parent.mkdir(parents=True, exist_ok=True)
    name = f"perf-shared-gpu-{uuid4().hex[:10]}"
    publisher, volume = name + "-publisher", name + "-targets"
    evidence = {"status": "running", "window_seconds": WINDOW_SECONDS, "arms": {},
                "scope": "mock exporter; shipped direct config and Workbench API with persisted Run fixtures"}
    containers = []
    state = {"available": True, "requests": []}
    current = {}

    async def exporter(request):
        observed = time.time()
        value = int(observed) % 100
        status = 200 if state["available"] else 503
        state["requests"].append({"at_unix_seconds": observed, "status": status, "value": value})
        if status == 503:
            return web.Response(status=status, text="mock GPU exporter unavailable")
        return web.Response(content_type="text/plain", text=(
            f'{METRIC}{{gpu="0",UUID="mock-gpu-1",gpu_target_id="{SPOOFED_ID}"}} {value}\n'
        ))

    async def sync():
        nonlocal current
        snapshot = {path.name: path.read_text() for path in tmp_path.glob("*.json")}
        if snapshot != current:
            await asyncio.to_thread(docker, "exec", "-i", publisher, "python", "-c", PUBLISH,
                                    stdin=json.dumps(snapshot))
            current = snapshot

    try:
        evidence["images"] = {image: docker("image", "inspect", image, "--format", "{{.Id}}").stdout.strip()
                              for image in (PROMETHEUS, PUBLISHER)}
        docker("volume", "create", volume)
        docker("run", "-d", "--pull=never", "--name", publisher, "--network", "none",
               "--mount", f"type=volume,source={volume},target=/targets", PUBLISHER, "sleep", "240")
        containers.append(publisher)
        app = web.Application()
        app.router.add_get("/metrics", exporter)
        async with TestServer(app, host="0.0.0.0") as server, aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=5)
        ) as client:
            address = f"{EXPORTER_HOST}:{server.port}"
            settings = ObservationSettings.parse({
                "discovery_dir": str(tmp_path),
                "targets": {"gpu": [{"address": address, "service_name": "mock-dcgm"}]},
            })
            shared_selector = shared_gpu_matchers((TARGET_ID,))

            for arm in ("per_run", "shared"):
                job = "gpu" if arm == "per_run" else "gpu-shared"
                report = evidence["arms"][arm] = {"requests": []}
                state.update(available=True, requests=report["requests"])
                prom = name + "-" + arm.replace("_", "-")
                docker("run", "-d", "--pull=never", "--name", prom, "-p", "127.0.0.1::9090",
                       "--add-host", f"{EXPORTER_HOST}:host-gateway",
                       "--mount", f"type=bind,source={CONFIG},target=/etc/prometheus/prometheus.yml,readonly",
                       "--mount", f"type=volume,source={volume},target=/etc/alloy/targets,readonly",
                       PROMETHEUS, "--config.file=/etc/prometheus/prometheus.yml")
                containers.append(prom)
                base = "http://" + docker("port", prom, "9090/tcp").stdout.strip()

                async def ready():
                    try:
                        async with client.get(base + "/-/ready") as response:
                            return response.status == 200
                    except aiohttp.ClientConnectionError:
                        return False

                async def get(route, **params):
                    async with client.get(base + "/api/v1/" + route, params=params) as response:
                        response.raise_for_status()
                        body = await response.json()
                        assert body["status"] == "success", body
                        return body["data"]

                async def query(expression, **params):
                    return (await get("query", query=expression, **params))["result"]

                async def targets():
                    rows = (await get("targets", state="active"))["activeTargets"]
                    return [row for row in rows if row["labels"].get("job") == job]

                async def project(selector, start, end):
                    queries = ([MetricQuery(METRIC, f"{METRIC}{{{selector}}}")] if selector == shared_selector
                               else _queries("gpu", (METRIC,), selector))
                    return await read_range_samples(client, base, queries, start_ms=start, end_ms=end, step_ms=1000)

                await wait_for(ready, f"{arm} Prometheus readiness")
                ids = RUNS if arm == "per_run" else ("shared-device",)
                registrations = {}
                for run_id in ids:
                    registration = DiscoveryRegistration(str(tmp_path))
                    if arm == "shared":
                        registration.publish({"shared-gpu": [{"targets": [address], "labels": {
                            "gpu_target_id": TARGET_ID, "service_name": "mock-dcgm",
                        }}]})
                    else:
                        group = discovery_targets(settings, run_id, server.port, registration.identity, replay=False)["gpu"]
                        registration.publish({"gpu": group})
                    registrations[run_id] = registration
                await sync()
                report["registered_at"] = time.time()
                published_files = dict(current)
                report["target_files"] = {path: json.loads(body) for path, body in current.items()}

                async def all_healthy():
                    rows = await targets()
                    return rows if len(rows) == len(ids) and all(row["health"] == "up" for row in rows) else None

                report["resident_targets"] = await wait_for(all_healthy, f"{arm} healthy resident targets")
                report["first_visible_at"] = time.time()
                raw_selector = f'{METRIC}{{job="{job}"}}'
                report["first_observed_series"] = await query(raw_selector + "[1m]")
                start = int(time.time()) + 1
                end = start + WINDOW_SECONDS
                report["fixed_window_unix_seconds"] = [start, end]
                await asyncio.sleep(max(0, end - time.time()) + 0.5)
                rows = await query(f"{raw_selector}[{WINDOW_SECONDS}s]", time=end)
                assert len(rows) == len(ids) and all(row["values"] for row in rows), rows
                report["fixed_window_series"] = rows
                report["fixed_window_http_gets"] = sum(start <= row["at_unix_seconds"] < end for row in report["requests"])
                report["fixed_window_stored_samples"] = sum(len(row["values"]) for row in rows)

                selectors = {run_id: scoped_selector(run_id) if arm == "per_run" else shared_selector
                             for run_id in RUNS}
                windows = ((start * 1000, (start + 14) * 1000), ((start + 6) * 1000, end * 1000))
                report["run_windows"] = {}
                for run_id, (first, last) in zip(RUNS, windows, strict=True):
                    raw = await project(selectors[run_id], first, last)
                    points = within_window(raw, first, last)
                    assert len(points) == 1 and source_times(points), (run_id, raw)
                    report["run_windows"][run_id] = {"start_ms": first, "end_ms": last,
                                                      "query_rows": raw, "in_window": points}
                first, second = [row["in_window"] for row in report["run_windows"].values()]
                assert identity(first[0]) == identity(second[0])
                assert set(source_times(first)) != set(source_times(second))

                if arm == "shared":
                    assert set(source_times(first)) & set(source_times(second)), report["run_windows"]
                    assert not set(rows[0]["metric"]) & {"benchmark_run_id", "observer_id", "observer_replay"}
                    assert rows[0]["metric"]["gpu_target_id"] == TARGET_ID
                    assert rows[0]["metric"]["exported_gpu_target_id"] == SPOOFED_ID
                    old_query = await project(scoped_selector(RUNS[0]), *windows[0])
                    report["existing_run_label_selector_on_shared_series"] = old_query
                    assert not old_query, old_query
                    warm_start = round(rows[0]["values"][0][0] * 1000) + 1
                    warm_end = warm_start + 1000
                    warm_raw = await project(shared_selector, warm_start, warm_end)
                    warm_filtered = within_window(warm_raw, warm_start, warm_end)
                    report["warm_lookback"] = {"start_ms": warm_start, "end_ms": warm_end,
                                                "raw": warm_raw, "in_window": warm_filtered}
                    assert any(point["sample_at_ms"] < warm_start for row in warm_raw for point in row["points"]
                               if point["availability"] == "available"), warm_raw
                    assert not source_times(warm_filtered), warm_filtered
                    await check_workbench(tmp_path / "results", stage_context, base, report, windows, warm_start, warm_end)

                removed_at = time.time()
                active_references = set(RUNS)
                active_references.remove(RUNS[0])
                if arm == "per_run":
                    registrations.pop(RUNS[0]).remove()
                    await sync()

                async def remaining_target():
                    current_targets = await targets()
                    return current_targets if len(current_targets) == 1 else None

                remaining = await wait_for(remaining_target, f"{arm} target remaining after A's reference removal")
                if arm == "per_run":
                    assert remaining[0]["labels"]["benchmark_run_id"] == RUNS[1]
                surviving = (f"{METRIC}{{{shared_selector}}}" if arm == "shared"
                             else f'{raw_selector[:-1]},{selectors[RUNS[1]]}}}')

                async def new_sample(after):
                    latest = await query(f"timestamp({surviving})")
                    return latest[0] if latest and float(latest[0]["value"][1]) > after else None

                continued = await wait_for(lambda: new_sample(removed_at), f"{arm} new B sample")
                report["remove_a"] = {"at": removed_at, "active_run_references": sorted(active_references),
                                      "remaining_targets": remaining, "new_sample_for_b": continued}
                if arm == "shared":
                    assert current == published_files
                    state["available"] = False
                    up = f"up{{{shared_selector}}}"

                    async def failed_scrape():
                        current_up = await query(up)
                        return current_up[0] if current_up and current_up[0]["value"][1] == "0" else None

                    failed = await wait_for(failed_scrape, "shared GPU failed scrape")
                    missing = await query(surviving, time=failed["value"][0])
                    assert not missing, missing
                    recovered_at = time.time()
                    state["available"] = True
                    recovered = await wait_for(lambda: new_sample(recovered_at), "shared GPU recovery")
                    report["outage"] = {"failed": failed, "missing": missing, "recovered": recovered}

                for registration in registrations.values():
                    registration.remove()
                await sync()
                docker("stop", "--time", "3", prom)

        baseline, shared = (evidence["arms"][arm] for arm in ("per_run", "shared"))
        assert baseline["fixed_window_http_gets"] > shared["fixed_window_http_gets"] > 0
        assert baseline["fixed_window_stored_samples"] > shared["fixed_window_stored_samples"] > 0
        evidence["status"] = "passed"
    except BaseException as exc:
        evidence["status"], evidence["error"] = "failed", repr(exc)
        raise
    finally:
        with output.open("x") as handle:
            json.dump(evidence, handle, indent=2)
            handle.write("\n")
        evidence["cleanup"] = {}
        for container in reversed(containers):
            logs = docker("logs", "--tail", "60", container, check=False)
            evidence["cleanup"][container] = {"logs": logs.stdout + logs.stderr,
                                              "rm_code": docker("rm", "-fv", container, check=False).returncode}
        evidence["cleanup"]["volume_rm_code"] = docker("volume", "rm", volume, check=False).returncode
        output.write_text(json.dumps(evidence, indent=2) + "\n")


@pytest.mark.skipif(not EVIDENCE_PATH, reason="set PERF_BENCHMARK_SHARED_GPU_EVIDENCE to run Docker experiment")
async def test_coverage_sees_stored_scrape_failures_between_grid_ticks(tmp_path, stage_context):
    output = Path(EVIDENCE_PATH).with_suffix(".coverage.json")
    assert not output.exists(), "use a fresh evidence output"
    output.parent.mkdir(parents=True, exist_ok=True)
    prom = f"perf-shared-gpu-coverage-{uuid4().hex[:10]}"
    volume = prom + "-tsdb"
    run_id = "run-coverage-grid"
    engine_run_id = "run-engine-coverage-grid"
    start = (int(time.time()) // 5 - 360) * 5000
    end = start + 1_200_000
    failed = start + 600_000
    engine_failed = start + 625_000
    matchers = shared_gpu_matchers((TARGET_ID,))
    selector = f"up{{{matchers}}}"
    metric = f'up{{job="gpu-shared",gpu_target_id="{TARGET_ID}",instance="mock-dcgm:9400"}}'
    engine_metric = (f'up{{job="inference",instance="mock-engine:8000",benchmark_run_id="{engine_run_id}",'
                     'observer_replay="0"}')
    exposition = "\n".join([
        "# TYPE up gauge",
        *(f"{metric} {int(tick != failed)} {tick // 1000}" for tick in range(start, end + 1, 5000)),
        *(f"{engine_metric} {int(tick != engine_failed)} {tick // 1000}" for tick in range(start, end + 1, 5000)),
        "# EOF\n",
    ])
    evidence = {"status": "running", "window_ms": [start, end], "failed_sample_ms": failed}
    started = False
    try:
        evidence["image"] = docker("image", "inspect", PROMETHEUS, "--format", "{{.Id}}").stdout.strip()
        docker("volume", "create", volume)
        mount = f"type=volume,source={volume},target=/prometheus"
        evidence["import"] = docker(
            "run", "--rm", "-i", "--pull=never", "--mount", mount, "--entrypoint", "/bin/sh", PROMETHEUS,
            "-ec", "cat > /tmp/history.openmetrics; promtool tsdb create-blocks-from openmetrics "
                   "/tmp/history.openmetrics /prometheus",
            stdin=exposition,
        ).stdout
        docker("run", "-d", "--pull=never", "--name", prom, "-p", "127.0.0.1::9090", "--mount", mount,
               PROMETHEUS)
        started = True
        base = "http://" + docker("port", prom, "9090/tcp").stdout.strip()
        await persist_run(tmp_path, stage_context, run_id, {"shared_gpu": [TARGET_ID]}, start, end)
        await persist_run(tmp_path, stage_context, engine_run_id, {
            "engines": [{"address": "mock-engine:8000", "service_name": "mock-engine"}],
        }, start, end)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as client:
            async def ready():
                try:
                    async with client.get(base + "/-/ready") as response:
                        return response.status == 200
                except aiohttp.ClientConnectionError:
                    return False

            await wait_for(ready, "Prometheus readiness for imported samples")
            async with client.get(base + "/api/v1/query", params={
                "query": selector + "[1200001ms]", "time": end / 1000,
            }) as response:
                response.raise_for_status()
                stored, = (await response.json())["data"]["result"]
            evidence["stored"] = stored
            assert len(stored["values"]) == 241
            assert [sample for sample in stored["values"] if sample[1] == "0"] == [[failed / 1000, "0"]]

            legacy_step = max(2000, (end - start + 58) // 59)
            legacy_first = end - (end - start) // legacy_step * legacy_step
            legacy_rows = await read_range_samples(client, base, (MetricQuery("up", selector),),
                                                   start_ms=legacy_first, end_ms=end, step_ms=legacy_step)
            evidence["legacy_grid"] = {"step_ms": legacy_step, "rows": legacy_rows}
            assert {point["value"] for row in within_window(legacy_rows, start, end)
                    for point in row["points"]} == {1}

        cases = {
            "full": ({}, "部分采集失败", 1),
            "first_sample": ({"from": failed, "to": failed + 4999}, "采集失败", 1),
            "last_sample": ({"from": failed - 4999, "to": failed}, "采集失败", 1),
            "single_instant": ({"from": failed, "to": failed}, "采集失败", 1),
            "empty": ({"from": failed + 1, "to": failed + 4999}, "无样本", 0),
        }
        coverage = evidence["coverage"] = {}
        engine_coverage = evidence["engine_coverage"] = {}
        async with TestClient(TestServer(create_app(tmp_path, prometheus_url=base))) as workbench:
            for name, (params, _, _) in cases.items():
                response = await workbench.get(f"/api/runs/{run_id}/coverage", params=params)
                assert response.status == 200, await response.text()
                coverage[name] = next(item for item in (await response.json())["items"] if item["source"] == "DCGM")
            for name, (params, _, _) in cases.items():
                engine_params = {key: tick + engine_failed - failed for key, tick in params.items()}
                response = await workbench.get(f"/api/runs/{engine_run_id}/coverage", params=engine_params)
                assert response.status == 200, await response.text()
                engine_coverage[name] = next(item for item in (await response.json())["items"] if item["source"] == "推理服务")
        for name, (_, state, targets) in cases.items():
            assert coverage[name] == {"source": "DCGM", "scope": "shared_device",
                                      "state": state, "observed_targets": targets}
            assert engine_coverage[name] == {"source": "推理服务", "state": state, "observed_targets": targets}
        evidence["status"] = "passed"
    except BaseException as exc:
        evidence["status"], evidence["error"] = "failed", repr(exc)
        raise
    finally:
        if started:
            evidence["container_rm_code"] = docker("rm", "-fv", prom, check=False).returncode
        evidence["volume_rm_code"] = docker("volume", "rm", volume, check=False).returncode
        with output.open("x") as handle:
            json.dump(evidence, handle, indent=2)
            handle.write("\n")
