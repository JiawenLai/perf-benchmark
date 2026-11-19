"""Opt-in acceptance of the direct profile's real Prometheus and Run paths.

PERF_BENCHMARK_DIRECT_SCRAPE_EVIDENCE=/tmp/direct-scrape.json \
    uv run --extra observation pytest tests/observation/test_direct_scrape_live.py

The fixture uses host.docker.internal mapped via Docker's host-gateway.
Override PERF_BENCHMARK_EXPORTER_HOST when the container uses another host address.
This exercises the shipped scrape config with private targets and mock servers.
"""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import time
from uuid import uuid4

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

from perf_benchmark.app.results import create_app, unix_ms
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader
from perf_benchmark.runtime.observation_discovery import DiscoveryRegistration


EVIDENCE_PATH = os.environ.get("PERF_BENCHMARK_DIRECT_SCRAPE_EVIDENCE")
PROMETHEUS = "prom/prometheus:v3.2.1"
PUBLISHER = "python:3.12-slim"
TRACE_ID = "0123456789abcdef0123456789abcdef"
CONFIG = Path(__file__).resolve().parents[2] / "deploy/observation/prometheus.direct.yaml"
PUBLISH = """
import json
from pathlib import Path
import sys

directory = Path("/targets")
snapshot = json.load(sys.stdin)
for name, content in snapshot.items():
    target = directory / name
    temporary = target.with_suffix(".tmp")
    temporary.write_text(content)
    temporary.replace(target)
for target in directory.glob("*.json"):
    if target.name not in snapshot:
        target.unlink()
"""


def docker(*args, stdin=None, check=True):
    return subprocess.run(["docker", *args], input=stdin, text=True, check=check,
                          capture_output=True, timeout=30)


async def wait_for(operation, description):
    try:
        async with asyncio.timeout(24):
            while True:
                if result := await operation():
                    return result
                await asyncio.sleep(0.2)
    except TimeoutError as exc:
        raise AssertionError(f"Timed out waiting for {description}") from exc


def run_config(root, port, exporter_host, targets):
    source = root / "fixture.jsonl"
    source.write_text(json.dumps({
        "id": "one", "question": "hello", "answer": "world", "input_tokens": 3, "output_tokens": 2,
    }) + "\n")
    exporter = f"{exporter_host}:{port}"
    return {
        "name": "direct scrape one-turn fixture",
        "logging": {"level": "WARNING", "stream": "stderr"},
        "observation": {
            "enabled": True, "host": "0.0.0.0", "advertise_host": exporter_host, "discovery_dir": str(targets),
            "targets": {
                "engines": [{"address": exporter, "metrics_path": "/engine", "engine": "vllm",
                             "model": "mock", "service_name": "mock-engine"}],
                "gpu": [{"address": exporter, "metrics_path": "/gpu", "service_name": "mock-gpu"}],
            },
        },
        "pipeline": {
            "loader": {"plugin": "hf-datasets", "settings": {
                "dataset": "json", "data_files": [str(source)], "split": "train", "batch_rows": 2,
                "cache_dir": str(root / "datasets"),
            }},
            "normalization": {"plugin": "gsm8k", "settings": {}},
            "selector": {"plugin": "token-length", "settings": {
                "input_tokens_gt": 0, "output_tokens_lt": 1000, "limit": 1,
            }},
            "executor": {"plugin": "openai-chat", "settings": {
                "base_url": f"http://127.0.0.1:{port}", "model": "mock", "max_tokens": 3,
            }},
            "scheduler": {"plugin": "turn-closed-loop", "settings": {
                "max_concurrency": 1, "stop": {"session_count": 1}, "on_exhausted": "error",
            }},
            "metrics": {"plugin": "standard", "settings": {"memory_limit": "64MB"}},
            "saver": {"plugin": "sqlite", "settings": {"path": str(root / "run.db")}},
            "exporter": {},
        },
    }


def fixture(state):
    async def complete(request):
        await request.json()
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n')
        await asyncio.sleep(state["reply_delay"])
        await response.write(
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
            b'"usage":{"prompt_tokens":3,"completion_tokens":1,"total_tokens":4}}\n\ndata: [DONE]\n\n'
        )
        return response

    async def engine(request):
        state["scrapes"].append({"generation": state["generation"], "time": time.time(), "ok": state["available"]})
        if not state["available"]:
            return web.Response(status=503, text="fixture endpoint down")
        return web.Response(
            headers={"Content-Type": "application/openmetrics-text; version=1.0.0; charset=utf-8"},
            text='vllm:num_requests_running{model_name="mock"} 1\n'
                 f'direct_acceptance_generation {state["generation"]}\n'
                 '# TYPE direct_acceptance_requests counter\n'
                 f'direct_acceptance_requests_total 1 # {{trace_id="{TRACE_ID}"}} 1\n# EOF\n',
        )

    async def gpu(request):
        lines = ['DCGM_FI_DEV_GPU_UTIL{gpu="0",UUID="mock-gpu-1"} 7']
        for card in range(2):
            labels = f'{{id="{card}",vdie_id="fixture-{card}",model_name="fixture"}}'
            lines.extend((f'npu_chip_info_utilization{labels} {card * 42}',
                          f'npu_chip_info_hbm_used_memory{labels} {4096 + card}',
                          f'npu_chip_info_power{labels} {90.5 + card}'))
        return web.Response(content_type="text/plain", text="\n".join(lines) + "\n")

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    app.router.add_get("/engine", engine)
    app.router.add_get("/gpu", gpu)
    return app


@pytest.mark.skipif(not EVIDENCE_PATH, reason="set PERF_BENCHMARK_DIRECT_SCRAPE_EVIDENCE to run Docker acceptance")
async def test_direct_scrape_real_short_run_and_outage(tmp_path, private_sealing_root):
    evidence_path = Path(EVIDENCE_PATH)
    assert not evidence_path.exists(), "use a fresh evidence output"
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    exporter_host = os.environ.get("PERF_BENCHMARK_EXPORTER_HOST", "host.docker.internal")
    name = f"perf-direct-acceptance-{uuid4().hex[:10]}"
    prom, publisher, volume = name + "-prom", name + "-publisher", name + "-targets"
    targets = tmp_path / "targets"
    targets.mkdir()
    state = {"available": True, "generation": 1, "scrapes": []}
    evidence = {"status": "running", "config": str(CONFIG), "exporter_host": exporter_host,
                "queries": [], "registration_events": [], "engine_scrapes": state["scrapes"]}
    containers = []
    run_task = None
    snapshot = {}

    async def sync():
        nonlocal snapshot
        current = {}
        for path in sorted(targets.glob("*.json")):
            try:
                current[path.name] = path.read_text()
            except FileNotFoundError:
                pass
        if current != snapshot:
            await asyncio.to_thread(docker, "exec", "-i", publisher, "python", "-c", PUBLISH,
                                    stdin=json.dumps(current))
            snapshot = current
            evidence["registration_events"].append({
                "time": time.time(), "files": {name: json.loads(body) for name, body in current.items()},
            })
        return current

    try:
        assert CONFIG.is_file(), f"missing deployment scrape config: {CONFIG}"
        evidence["images"] = {image: docker("image", "inspect", image, "--format", "{{.Id}}").stdout.strip()
                              for image in (PROMETHEUS, PUBLISHER)}
        docker("volume", "create", volume)
        docker("run", "-d", "--pull=never", "--name", publisher, "--network", "none",
               "--mount", f"type=volume,source={volume},target=/targets", PUBLISHER, "sleep", "180")
        containers.append(publisher)
        docker("run", "-d", "--pull=never", "--name", prom, "-p", "127.0.0.1::9090",
               "--add-host", "host.docker.internal:host-gateway",
               "--mount", f"type=bind,source={CONFIG},target=/etc/prometheus/prometheus.yml,readonly",
               "--mount", f"type=volume,source={volume},target=/etc/alloy/targets,readonly",
               PROMETHEUS, "--config.file=/etc/prometheus/prometheus.yml", "--storage.tsdb.retention.time=7d",
               "--enable-feature=exemplar-storage")
        containers.append(prom)
        prom_url = "http://" + docker("port", prom, "9090/tcp").stdout.strip()
        async with TestServer(fixture(state), host="0.0.0.0") as server, aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=5)
        ) as client:
            async def query(expression, route="query", **params):
                async with client.get(f"{prom_url}/api/v1/{route}", params={"query": expression, **params}) as response:
                    body = await response.json()
                    evidence["queries"].append({"route": route, "query": expression, "params": params, "body": body})
                    response.raise_for_status()
                    assert body["status"] == "success", body
                    return body["data"] if route == "query_exemplars" else body["data"]["result"]

            async def ready():
                try:
                    async with client.get(prom_url + "/-/ready") as response:
                        return response.status == 200
                except aiohttp.ClientConnectionError:
                    return False

            async def sample(expression, value="1"):
                await sync()
                return next((row for row in await query(expression) if row["value"][1] == value), None)

            await wait_for(ready, "Prometheus readiness")

            async def capture_run(label, reply_delay):
                nonlocal run_task
                root = tmp_path / label
                root.mkdir()
                state["reply_delay"] = reply_delay
                run_task = asyncio.create_task(Coordinator().execute(
                    run_config(root, server.port, exporter_host, targets), base_dir=root,
                ))
                async with asyncio.timeout(45):
                    while not run_task.done():
                        await sync()
                        await asyncio.wait([run_task], timeout=0.2)
                    run = run_task.result()
                assert run.status == "succeeded"

                def read_summary():
                    return SQLiteResultReader(Path(run.artifacts["database"])).summary(run.id)

                summary = await asyncio.to_thread(read_summary)
                assert summary["turn_count"] == 1
                evidence[f"{label}_run_result"] = {
                    "run_id": run.id, "status": run.status, "turn_count": summary["turn_count"],
                    "started_at": run.started_at, "finished_at": run.finished_at,
                }
                assert not await sync(), "Observer must remove its discovery files"
                selector = f'benchmark_run_id="{run.id}",observer_replay="0"'
                history = {job: await query(f'up{{{selector},job="{job}"}}[2m]')
                           for job in ("perf-benchmark", "inference", "gpu")}
                history["terminal"] = await query(
                    f'perf_benchmark_status{{{selector},job="perf-benchmark",scope="runs",status="succeeded"}}[2m]'
                )
                evidence[f"{label}_run_raw_samples"] = history
                finish_ms = unix_ms(run.finished_at)
                last_sample_ms = max((round(stamp * 1000) for rows in history.values() for row in rows
                                      for stamp, value in row["values"] if value == "1"), default=finish_ms)
                async with TestClient(TestServer(create_app(root, prometheus_url=prom_url))) as workbench:
                    route = f"/api/runs/{run.id}/monitor"
                    for window, suffix in (("default", ""), ("extended", f"?to={max(finish_ms, last_sample_ms)}")):
                        response = await workbench.get(route + suffix)
                        assert response.status == 200, await response.text()
                        evidence[f"{label}_workbench_{window}"] = await response.json()
                    if label == "stable":
                        gpu = next(g for g in evidence["stable_workbench_default"]["items"] if g["group"] == "gpu")
                        devices = {d["label"]: d["key"] for d in gpu["devices"]}
                        dashboard = json.loads((CONFIG.parent / "overview.json").read_text())
                        panels = [p for row in dashboard["panels"] for p in [row, *row.get("panels", [])]]
                        for card in range(2):
                            instance = f"{exporter_host}:{server.port}"
                            device = devices[f"{instance} · NPU {card}"]
                            response = await workbench.get(route, params={"group": "gpu", "device": device})
                            group, = (await response.json())["items"]
                            expected = {"npu_chip_info_utilization": (card * 42, "%"),
                                        "npu_chip_info_hbm_used_memory": (4096 + card, "MB"),
                                        "npu_chip_info_power": (90.5 + card, "W")}
                            assert {s["metric"]: (s["value"], s["unit"]) for s in group["series"]} == expected
                            for series in group["series"]:
                                target, = [t for p in panels for t in p.get("targets", [])
                                           if t.get("expr", "").startswith(series["metric"] + "{")]
                                expr = target["expr"].replace("$run", run.id).replace("${npu_instance}", ".*")
                                expr = expr.replace("${npu_id}", str(card))
                                sample, = await query(expr, time=series["points"][-1]["evaluated_at_ms"] / 1000)
                                assert sample["metric"]["vdie_id"] == f"fixture-{card}"
                                assert float(sample["value"][1]) == series["value"]
                return run, selector

            # A short Run may finish between scrapes. Capture the actual window without a coverage assertion.
            await capture_run("short", 0.3)
            run, live = await capture_run("stable", 16)
            registered = next(
                target["labels"] for event in evidence["registration_events"]
                for name, items in event["files"].items() if name.endswith(".benchmark.json")
                for target in items if target["labels"]["benchmark_run_id"] == run.id
            )
            groups = {item["group"]: item for item in evidence["stable_workbench_default"]["items"]}
            cpu = next(series for series in groups["client"]["series"] if series["metric"] == "cpu_percent"
                       and series["identity"]["process"] == "benchmark")
            assert cpu["identity"]["observer_id"] == registered["observer_id"]
            assert cpu["identity"]["job"] == "perf-benchmark" and cpu["identity"]["benchmark_run_id"] == run.id
            assert cpu["sample_time_basis"] == "collector_sample"
            point = next(point for point in reversed(cpu["points"]) if point["availability"] == "available")
            raw_stamp = await query(f'perf_benchmark_resource_sample_unixtime{{{live},metric="cpu_percent",'
                                    'process="benchmark"}', time=point["evaluated_at_ms"] / 1000)
            assert point["sample_at_ms"] == round(float(raw_stamp[0]["value"][1]) * 1000)
            for kind, job, metric in (("service", "inference", "vllm:num_requests_running"),
                                      ("gpu", "gpu", "DCGM_FI_DEV_GPU_UTIL")):
                series = next(series for series in groups[kind]["series"] if series["metric"] == metric)
                assert series["identity"]["job"] == job and series["identity"]["benchmark_run_id"] == run.id
                assert series["sample_time_basis"] == "prometheus_sample"
                assert any(point["availability"] == "available" for point in series["points"])
            outage = DiscoveryRegistration(str(targets))
            outage.publish({"engines": [{"targets": [f"{exporter_host}:{server.port}"], "labels": {
                "__metrics_path__": "/engine", "benchmark_run_id": "controlled-outage", "observer_replay": "0",
            }}]})
            outage_selector = '{benchmark_run_id="controlled-outage",job="inference"}'
            generation = "direct_acceptance_generation" + outage_selector
            up = "up" + outage_selector
            baseline = await wait_for(lambda: sample(generation), "outage fixture initial scrape")
            state.update(available=False, generation=2)
            down = await wait_for(lambda: sample(up, "0"), "failed scrape")
            assert not await query(generation, time=down["value"][0]), "failed scrape retained a current generation"
            state.update(available=True, generation=3)
            recovered = await wait_for(lambda: sample(generation, "3"), "successful recovery scrape")
            raw = await query(generation + "[2m]")
            values = {value for series in raw for _, value in series["values"]}
            assert values == {"1", "3"}, values
            exemplars = await query("direct_acceptance_requests_total" + outage_selector, "query_exemplars",
                                    start=baseline["value"][0] - 10, end=recovered["value"][0])
            assert any(exemplar["labels"].get("trace_id") == TRACE_ID for row in exemplars for exemplar in row["exemplars"])
            evidence["outage"] = {"initial": baseline, "failed": down, "recovered": recovered,
                                  "stored_generations": raw, "exemplars": exemplars}

            # Keep the source and target file alive while the same TSDB is stopped.
            docker("stop", "--time", "3", prom)
            stopped_at = time.time()
            state["generation"] = 4
            async with client.get(f"http://127.0.0.1:{server.port}/engine") as response:
                source_body = await response.text()
                assert response.status == 200 and "direct_acceptance_generation 4\n" in source_body
            await asyncio.sleep(5)
            state["generation"] = 5
            start_requested_at = time.time()
            docker("start", prom)
            prom_url = "http://" + docker("port", prom, "9090/tcp").stdout.strip()
            await wait_for(ready, "same Prometheus TSDB readiness after restart")
            after_restart = await wait_for(lambda: sample(generation, "5"), "new scrape after backend restart")
            retained = await query(generation + "[2m]")
            retained_values = {value for series in retained for _, value in series["values"]}
            assert retained_values == {"1", "3", "5"}, retained_values
            evidence["backend_restart"] = {
                "stopped_at": stopped_at, "start_requested_at": start_requested_at,
                "source_exposition_while_stopped": source_body,
                "first_new_sample": after_restart, "stored_generations": retained,
            }

            outage.remove()
            await sync()

            async def removed():
                return not await query(up)

            await wait_for(removed, "removed outage target absent")
            evidence["status"] = "passed"
    except BaseException as exc:
        evidence["status"], evidence["error"] = "failed", repr(exc)
        if isinstance(exc, subprocess.CalledProcessError):
            evidence["docker_error"] = {"stdout": exc.stdout, "stderr": exc.stderr}
        raise
    finally:
        if run_task is not None:
            if not run_task.done():
                run_task.cancel()
            run_result, = await asyncio.gather(run_task, return_exceptions=True)
            if isinstance(run_result, BaseException):
                evidence["run_task_error"] = repr(run_result)
        with evidence_path.open("x") as handle:
            json.dump(evidence, handle, indent=2)
            handle.write("\n")
        evidence["cleanup"] = {}
        for container in reversed(containers):
            logs = docker("logs", "--tail", "60", container, check=False)
            evidence["cleanup"][container] = {"logs": logs.stdout + logs.stderr,
                                              "rm_code": docker("rm", "-fv", container, check=False).returncode}
        evidence["cleanup"]["volume_rm_code"] = docker("volume", "rm", volume, check=False).returncode
        evidence_path.write_text(json.dumps(evidence, indent=2) + "\n")
