"""Compare actual /monitor routes against one real Prometheus TSDB and Run.

Run with the repository virtualenv. Raw evidence belongs outside Git. Use
``--fixture-exporter`` to provide separate, explicitly synthetic engine/GPU
exporters for the production-CLI observation harness. Their metric values are
load fixtures, never measurements of an inference engine or physical GPU.

The main experiment reads an existing production Run with both controlled
targets configured. Preflight checks all six client, four engine, and three GPU
metrics (the baseline contract has two GPU metrics). A transparent proxy
forwards every query to Prometheus, then delays delivery for slow/timeout cases.
It never substitutes responses. Both revisions read exactly the same saved Run
and fixed five-minute window. Short source runs leave a sparse history window.
"""

import argparse
import asyncio
from contextlib import asynccontextmanager
from hashlib import sha256
import inspect
import json
import math
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
import time

import aiohttp
from aiohttp import web
import psutil
from prometheus_client.parser import text_string_to_metric_families


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def percentile(values, quantile):
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * quantile
    low = math.floor(position)
    return ordered[low] + (ordered[math.ceil(position)] - ordered[low]) * (position - low)


def summary(values):
    return {"count": len(values), "min": min(values) if values else None,
            "max": max(values) if values else None,
            **{name: percentile(values, fraction) for name, fraction in
               (("p50", .5), ("p95", .95), ("p99", .99))}}


def trend(values):
    if not values:
        return {"availability": "unavailable", "reason": "no_samples"}
    return {"availability": "available", "first": values[0], "last": values[-1],
            "delta": values[-1] - values[0], "min": min(values), "max": max(values)}


def metric_coverage(payload, variant):
    metrics = {}
    for group in payload.get("items", []):
        for series in group["series"]:
            key = group["group"] + ":" + series["metric"]
            row = metrics.setdefault(key, {"series": 0, "evaluations": 0, "available_evaluations": 0,
                                           "source_from_ms": None, "source_to_ms": None})
            row["series"] += 1
            for point in series["points"]:
                row["evaluations"] += 1
                value = point.get("value")
                finite = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
                if finite and (variant == "baseline" or point.get("availability") == "available"):
                    row["available_evaluations"] += 1
                stamp = point.get("sample_at_ms")
                if isinstance(stamp, (int, float)) and math.isfinite(stamp):
                    row["source_from_ms"] = stamp if row["source_from_ms"] is None else min(stamp, row["source_from_ms"])
                    row["source_to_ms"] = stamp if row["source_to_ms"] is None else max(stamp, row["source_to_ms"])
    return metrics


def expected_metrics(variant):
    # These controlled exporters intentionally expose all four engine counters.
    result = {"client:cpu_percent", "client:rss_bytes", "client:loop_lag_seconds", "client:queued",
              "client:processing", "client:state_age_seconds", "service:vllm:num_requests_running",
              "service:vllm:num_requests_waiting", "service:sglang:num_running_reqs", "service:sglang:num_queue_reqs",
              "gpu:DCGM_FI_DEV_GPU_UTIL", "gpu:DCGM_FI_DEV_FB_USED"}
    if variant == "candidate":
        result.add("gpu:DCGM_FI_DEV_POWER_USAGE")
    return result


def source_metric_coverage(bodies, variant):
    """Check all query results before the application's display-series limit."""
    pairs = {}
    for _, body in bodies:
        payload = json.loads(body)
        for series in payload.get("data", {}).get("result", []):
            labels = dict(series["metric"])
            raw_name = labels.pop("__name__", None)
            if variant == "candidate":
                projection = labels.pop("perf_benchmark_projection", "")
                if ":" not in projection:
                    raise ValueError("candidate query lacks explicit projection identity")
                name, kind = projection.rsplit(":", 1)
                if kind not in {"value", "stamp"}:
                    raise ValueError("unknown candidate projection")
            else:
                name, kind = raw_name, "value"
            key = name, tuple(sorted(labels.items()))
            row = pairs.setdefault(key, {"value": {}, "stamp": {}})
            for tick, value in series.get("values", []):
                row[kind][tick] = float(value)
    output = {}
    for (name, identity), row in pairs.items():
        labels = dict(identity)
        metric = labels["metric"] if name == "perf_benchmark_resource" else name
        group = "client" if name == "perf_benchmark_resource" else "gpu" if name.startswith("DCGM_") else "service"
        record = output.setdefault(group + ":" + metric, {"series": 0, "value_evaluations": 0,
                                                            "paired_evaluations": 0, "source_from_ms": None, "source_to_ms": None})
        record["series"] += 1
        for tick, value in row["value"].items():
            if not math.isfinite(value):
                continue
            record["value_evaluations"] += 1
            stamp = row["stamp"].get(tick)
            if stamp is not None and math.isfinite(stamp) and stamp <= tick:
                record["paired_evaluations"] += 1
                millis = round(stamp * 1000)
                record["source_from_ms"] = millis if record["source_from_ms"] is None else min(millis, record["source_from_ms"])
                record["source_to_ms"] = millis if record["source_to_ms"] is None else max(millis, record["source_to_ms"])
    return output


def identity(source):
    def git(*args):
        result = subprocess.run(["git", "-C", str(source), *args], capture_output=True, text=True)
        return result.stdout.strip() if result.returncode == 0 else None
    names = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "perf_benchmark")
    digest = sha256()
    paths = sorted(set(names.split("\0")) - {""}) if names is not None else []
    for name in paths:
        path = source / name
        digest.update(name.encode() + b"\0")
        digest.update(sha256(path.read_bytes()).digest() if path.is_file() else b"missing")
    return {"path": str(source), "commit": git("rev-parse", "HEAD"),
            "status": git("status", "--short"), "diff_stat": git("diff", "--stat"),
            "production_file_count": len(paths),
            "production_content_sha256": digest.hexdigest() if names is not None else None}


@asynccontextmanager
async def server(app, host="127.0.0.1"):
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        site = web.TCPSite(runner, host, 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}", port
    finally:
        await runner.cleanup()


async def stopped():
    event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, event.set)
    await event.wait()


async def fixture_exporter():
    engine = '\n'.join(f'{name}{{model_name="query-cost-fixture"}} {value}' for name, value in (
        ("vllm:num_requests_running", 2), ("vllm:num_requests_waiting", 1),
        ("sglang:num_running_reqs", 2), ("sglang:num_queue_reqs", 1))) + "\n"
    gpu = '\n'.join(f'{name}{{gpu="0",UUID="query-cost-fixture-0",Hostname="controlled-fixture"}} {value}'
                    for name, value in (("DCGM_FI_DEV_GPU_UTIL", 30), ("DCGM_FI_DEV_FB_USED", 1024),
                                        ("DCGM_FI_DEV_POWER_USAGE", 50))) + "\n"
    first, second = web.Application(), web.Application()

    async def engine_metrics(request):
        return web.Response(text=engine, content_type="text/plain")

    async def gpu_metrics(request):
        return web.Response(text=gpu, content_type="text/plain")

    first.router.add_get("/metrics", engine_metrics)
    second.router.add_get("/metrics", gpu_metrics)
    async with server(first, "0.0.0.0") as (_, engine_port), server(second, "0.0.0.0") as (_, gpu_port):
        print(json.dumps({"engine_port": engine_port, "gpu_port": gpu_port,
                          "scope": "controlled metric values, actual Prometheus scraping"}), flush=True)
        await stopped()


async def worker(args):
    sys.path.insert(0, str(args.source))
    from perf_benchmark.app.results import create_app
    source = Path(inspect.getfile(create_app)).resolve()
    if not source.is_relative_to(args.source):
        raise RuntimeError(f"Wrong imported revision: {source}")
    app = create_app(args.results_root, prometheus_url=args.prometheus_url)
    async with server(app) as (url, _):
        print(json.dumps({"ready": url, "source": str(source)}), flush=True)

        async def sample_tasks():
            while True:
                print(json.dumps({"at_ns": time.perf_counter_ns(),
                                  "task_count": len(asyncio.all_tasks())}), flush=True)
                await asyncio.sleep(.5)

        task = asyncio.create_task(sample_tasks())
        try:
            await stopped()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


class Proxy:
    def __init__(self, upstream, delay):
        self.upstream, self.delay = upstream.rstrip("/"), delay
        self.records = []
        self.bodies = []
        self.connections = set()
        self.backend_connections = 0
        self.active = 0
        self.maximum_active = 0

    async def connection_created(self, session, trace_context, params):
        self.backend_connections += 1

    async def forward(self, request):
        self.connections.add(request.transport.get_extra_info("peername"))
        record = {"at_ns": time.perf_counter_ns(), "path": request.path,
                  "query": dict(request.query), "delay_seconds": self.delay}
        self.records.append(record)
        ordinal = len(self.records) - 1
        self.active += 1
        self.maximum_active = max(self.maximum_active, self.active)
        try:
            async with self.client.get(self.upstream + request.path, params=request.query) as response:
                body = await response.read()
                self.bodies.append((ordinal, body))
                record.update(status=response.status, bytes=len(body),
                              upstream_ms=(time.perf_counter_ns() - record["at_ns"]) / 1e6)
                if self.delay:
                    await asyncio.sleep(self.delay)
                return web.Response(body=body, status=response.status,
                                    content_type=response.content_type)
        except asyncio.CancelledError:
            record["error"] = "cancelled"
            raise
        except (aiohttp.ClientError, TimeoutError) as exc:
            record["error"] = type(exc).__name__
            raise web.HTTPBadGateway() from exc
        finally:
            self.active -= 1
            record["finished_at_ns"] = time.perf_counter_ns()

    @asynccontextmanager
    async def serve(self):
        trace = aiohttp.TraceConfig()
        trace.on_connection_create_end.append(self.connection_created)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10), trace_configs=[trace]) as client:
            self.client = client
            app = web.Application()
            app.router.add_get("/{tail:.*}", self.forward)
            async with server(app) as (url, _):
                yield url


async def prometheus_process(client, base, path):
    try:
        requested_at = time.perf_counter_ns()
        async with client.get(base.rstrip("/") + "/metrics") as response:
            response.raise_for_status()
            raw = await response.text()
        received_at = time.perf_counter_ns()
        path.write_text(raw)
        names = {"process_cpu_seconds_total", "process_resident_memory_bytes", "process_open_fds"}
        values = {sample.name: sample.value for family in text_string_to_metric_families(raw)
                  for sample in family.samples if sample.name in names}
        return {"availability": "available", "requested_at_ns": requested_at, "received_at_ns": received_at, **values}
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        return {"availability": "unavailable", "reason": type(exc).__name__}


def process_sample(process):
    try:
        with process.oneshot():
            cpu = process.cpu_times()
            return {"at_ns": time.perf_counter_ns(), "cpu_seconds": cpu.user + cpu.system,
                    "rss_bytes": process.memory_info().rss, "fds": process.num_fds()}
    except psutil.Error as exc:
        return {"at_ns": time.perf_counter_ns(), "error": type(exc).__name__}


async def one_case(args, source, variant, viewers, mode, repetition):
    directory = args.output / f"{repetition:02}-{viewers}viewer-{mode}-{variant}"
    directory.mkdir()
    responses, process_samples = [], []
    proxy = Proxy(args.prometheus_url, {"normal": 0, "slow": 3, "timeout": 6}[mode])
    error_file = (directory / "service.stderr.log").open("wb")
    output_file = (directory / "service.stdout.log").open("w")
    child = None
    reader_task = None
    sampler = None
    try:
        async with proxy.serve() as proxy_url:
            environment = {**os.environ, "PYTHONPATH": str(source), "PYTHONUNBUFFERED": "1"}
            command = [sys.executable, str(Path(__file__).resolve()), "--worker", "--source", str(source),
                       "--results-root", str(args.results_root), "--prometheus-url", proxy_url]
            child = await asyncio.create_subprocess_exec(*command, cwd=source, env=environment,
                                                        stdout=asyncio.subprocess.PIPE, stderr=error_file)
            ready = json.loads(await asyncio.wait_for(child.stdout.readline(), 30))
            output_file.write(json.dumps(ready) + "\n")
            output_file.flush()
            if "ready" not in ready:
                raise RuntimeError(f"No ready message: {ready}")
            task_samples = []

            async def read_output():
                async for raw in child.stdout:
                    output_file.write(raw.decode())
                    output_file.flush()
                    entry = json.loads(raw)
                    if "task_count" in entry:
                        task_samples.append(entry)

            reader_task = asyncio.create_task(read_output())
            process = psutil.Process(child.pid)
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as client:
                prom_before = await prometheus_process(client, args.prometheus_url, directory / "prometheus-before.txt")
                first = process_sample(process)
                process_samples.append(first)

                async def sample_process():
                    while True:
                        await asyncio.sleep(.5)
                        process_samples.append(process_sample(process))

                sampler = asyncio.create_task(sample_process())
                start = time.perf_counter_ns()

                async def viewer(viewer_id):
                    for sequence in range(args.cycles):
                        due = start + int(sequence * args.refresh_seconds * 1e9)
                        await asyncio.sleep(max(0, (due - time.perf_counter_ns()) / 1e9))
                        sent = time.perf_counter_ns()
                        record = {"viewer": viewer_id, "sequence": sequence, "at_ns": sent,
                                  "schedule_lag_ms": max(0, sent - due) / 1e6}
                        try:
                            async with client.get(ready["ready"] + f"/api/runs/{args.run_id}/monitor",
                                                  params={"from": args.end_ms - 300_000, "to": args.end_ms}) as response:
                                body = await response.read()
                                record.update(status=response.status, bytes=len(body),
                                              duration_ms=(time.perf_counter_ns() - sent) / 1e6)
                                (directory / f"response-{viewer_id}-{sequence:03}.json").write_bytes(body)
                                decoded = json.loads(body)
                                if not isinstance(decoded, dict):
                                    raise ValueError("monitor response is not an object")
                                record["groups"] = [{"group": group["group"], "state": group["state"],
                                                     "series": len(group["series"])}
                                                    for group in decoded.get("items", [])]
                                record["metric_coverage"] = metric_coverage(decoded, variant)
                        except (aiohttp.ClientError, TimeoutError, ValueError, TypeError, KeyError) as exc:
                            record.update(error=type(exc).__name__, duration_ms=(time.perf_counter_ns() - sent) / 1e6)
                        responses.append(record)

                await asyncio.gather(*(viewer(index) for index in range(viewers)))
                end = time.perf_counter_ns()
                last = process_sample(process)
                process_samples.append(last)
                sampler.cancel()
                await asyncio.gather(sampler, return_exceptions=True)
                sampler = None
                prom_after = await prometheus_process(client, args.prometheus_url, directory / "prometheus-after.txt")
                # Observe cancellation/drain and residual resources after the final timeout.
                await asyncio.sleep(proxy.delay + 1)
                settled = process_sample(process)
                process_samples.append(settled)
                active_after_settle = proxy.active
            child.terminate()
            await asyncio.wait_for(child.wait(), 15)
            await reader_task
            reader_task = None
        save(directory / "requests.json", responses)
        save(directory / "proxy.json", proxy.records)
        save(directory / "process.json", process_samples)
        save(directory / "prometheus-process.json", {"before": prom_before, "after": prom_after})
        elapsed = (end - start) / 1e9
        app_elapsed = (last["at_ns"] - first["at_ns"]) / 1e9
        cpu = last.get("cpu_seconds", math.nan) - first.get("cpu_seconds", math.nan)
        prom_cpu = prom_after.get("process_cpu_seconds_total", math.nan) - prom_before.get("process_cpu_seconds_total", math.nan)
        prom_elapsed = (prom_after.get("received_at_ns", math.nan) - prom_before.get("received_at_ns", math.nan)) / 1e9
        prom_min_elapsed = (prom_after.get("requested_at_ns", math.nan) - prom_before.get("received_at_ns", math.nan)) / 1e9
        prom_max_elapsed = (prom_after.get("received_at_ns", math.nan) - prom_before.get("requested_at_ns", math.nan)) / 1e9
        prom_reason = "process_counter_reset" if prom_cpu < 0 else "process_counter_unavailable" if not math.isfinite(prom_cpu) else None
        if prom_reason:
            prom_cpu = math.nan
        measured = [entry for entry in process_samples if start <= entry["at_ns"] <= end]
        group_states = {}
        for response in responses:
            for group in response.get("groups", []):
                key = group["group"] + ":" + group["state"]
                group_states[key] = group_states.get(key, 0) + 1
        record = {"variant": variant, "viewers": viewers, "mode": mode, "repetition": repetition,
                  "duration_seconds": elapsed, "requests": len(responses),
                  "latency_ms": summary([entry["duration_ms"] for entry in responses]),
                  "schedule_lag_ms": summary([entry["schedule_lag_ms"] for entry in responses]),
                  "errors": [entry for entry in responses if entry.get("error") or entry.get("status") != 200],
                  "group_states": group_states,
                  "metric_coverage": responses[0].get("metric_coverage", {}) if responses else {},
                  "source_metric_coverage": source_metric_coverage(proxy.bodies, variant),
                  "response_bytes": summary([entry["bytes"] for entry in responses if "bytes" in entry]),
                  "app_cpu_seconds": cpu if math.isfinite(cpu) else None,
                  "app_cpu_availability": "available" if math.isfinite(cpu) else "unavailable",
                  "app_cpu_observation_window_seconds": app_elapsed,
                  "app_cpu_percent_one_core": cpu / app_elapsed * 100 if math.isfinite(cpu) and app_elapsed > 0 else None,
                  "app_rss_bytes": summary([entry["rss_bytes"] for entry in measured if "rss_bytes" in entry]),
                  "prometheus_cpu_seconds": prom_cpu if math.isfinite(prom_cpu) else None,
                  "prometheus_cpu_availability": "available" if math.isfinite(prom_cpu) else "unavailable",
                  "prometheus_cpu_reason": prom_reason,
                  "prometheus_observation_window_seconds": prom_elapsed if math.isfinite(prom_elapsed) else None,
                  "prometheus_observation_window_bounds_seconds": [prom_min_elapsed, prom_max_elapsed] if math.isfinite(prom_min_elapsed) else None,
                  "prometheus_cpu_percent_one_core": prom_cpu / prom_elapsed * 100 if math.isfinite(prom_cpu) and prom_min_elapsed > 0 else None,
                  "prometheus_cpu_percent_one_core_bounds": [prom_cpu / prom_max_elapsed * 100, prom_cpu / prom_min_elapsed * 100]
                  if math.isfinite(prom_cpu) and prom_min_elapsed > 0 else None,
                  "prometheus_cpu_percent_availability": "estimated" if math.isfinite(prom_cpu) and prom_min_elapsed > 0 else "unavailable",
                  "prometheus_cpu_percent_reason": prom_reason if prom_reason else None if prom_min_elapsed > 0 else "overlapping_observation_boundaries",
                  "prometheus_cpu_percent_basis": "estimated between HTTP observations; counter sampling occurs within each request/response boundary",
                  "outbound_queries": len(proxy.records), "proxy_response_bytes": sum(entry.get("bytes", 0) for entry in proxy.records),
                  "app_new_backend_connections": len(proxy.connections), "proxy_new_backend_connections": proxy.backend_connections,
                  "max_outstanding_proxy_queries": proxy.maximum_active, "active_queries_after_settle": active_after_settle,
                  "fds": trend([entry["fds"] for entry in process_samples if "fds" in entry]),
                  "tasks": trend([entry["task_count"] for entry in task_samples]),
                  "settled_process": settled, "service_exit_code": child.returncode,
                  "evidence": str(directory)}
        save(directory / "summary.json", record)
        return record
    finally:
        if sampler:
            sampler.cancel()
            await asyncio.gather(sampler, return_exceptions=True)
        if child and child.returncode is None:
            child.terminate()
            try:
                await asyncio.wait_for(child.wait(), 15)
            except TimeoutError:
                child.kill()
                await child.wait()
        if reader_task:
            await reader_task
        output_file.close()
        error_file.close()
        save(directory / "requests.json", responses)
        save(directory / "proxy.json", proxy.records)
        save(directory / "process.json", process_samples)
        for ordinal, body in proxy.bodies:
            (directory / f"prometheus-response-{ordinal:04}.json").write_bytes(body)


async def run(args):
    args.output.mkdir(parents=True)
    report = {"status": "running", "baseline": identity(args.baseline), "candidate": identity(args.candidate),
              "environment": {"python": sys.version, "platform": platform.platform(), "cpu_count": os.cpu_count(),
                              "aiohttp": aiohttp.__version__, "psutil": psutil.__version__, "command": sys.argv,
                              "harness_sha256": sha256(Path(__file__).read_bytes()).hexdigest()},
              "run_id": args.run_id, "results_root": str(args.results_root), "prometheus_url": args.prometheus_url,
              "window": {"from_ms": args.end_ms - 300_000, "to_ms": args.end_ms},
              "cycles_per_viewer": args.cycles, "refresh_seconds": args.refresh_seconds,
              "scope": ["Actual production /monitor handlers and shared persisted Run/Prometheus TSDB.",
                        "Each revision keeps its native response contract; candidate source-time/availability fields and power metric add work.",
                        "No retries or dropped requests. Each viewer waits for its prior response before refreshing.",
                        "Slow/timeout proxy forwards real queries before delaying response delivery by 3/6 seconds.",
                        "Application CPU excludes fixture/proxy/controller. Task sampling adds equal 0.5-second worker telemetry.",
                        "Prometheus cumulative process CPU includes background scrapes and metric collection within its observation boundaries.",
                        "Quantiles describe these finite samples; no inference about production tail latency.",
                        "Absence of source samples in the five-minute window is retained, never filled.",
                        "Preflight requires at least one available evaluation per expected metric, allowing partial initial CPU coverage."],
              "preflight": [], "cases": []}
    save(args.output / "report.json", report)
    try:
        preflight_args = argparse.Namespace(**vars(args))
        preflight_args.cycles = 1
        for variant, source in (("baseline", args.baseline), ("candidate", args.candidate)):
            check = await one_case(preflight_args, source, variant, 1, "normal", 0)
            report["preflight"].append(check)
            save(args.output / "report.json", report)
            counter = "paired_evaluations" if variant == "candidate" else "value_evaluations"
            missing = [name for name in sorted(expected_metrics(variant))
                       if check["source_metric_coverage"].get(name, {}).get(counter, 0) == 0]
            visible = expected_metrics(variant) - {"client:loop_lag_seconds", "client:queued", "client:processing", "client:state_age_seconds"}
            missing += [name + ":visible" for name in sorted(visible)
                        if check["metric_coverage"].get(name, {}).get("available_evaluations", 0) == 0]
            if missing or check["errors"]:
                raise RuntimeError(f"{variant} functional preflight failed: missing available metrics {missing}; HTTP errors {check['errors']}")
        for repetition in range(1, args.rounds + 1):
            revisions = [("baseline", args.baseline), ("candidate", args.candidate)]
            if repetition % 2 == 0:
                revisions.reverse()
            for viewers in (1, 4):
                for mode in ("normal", "slow", "timeout"):
                    for variant, source in revisions:
                        record = await one_case(args, source, variant, viewers, mode, repetition)
                        report["cases"].append(record)
                        save(args.output / "report.json", report)
                        print(json.dumps({key: record[key] for key in ("variant", "viewers", "mode", "repetition", "latency_ms", "outbound_queries")}), flush=True)
        report["status"] = "complete"
        for variant, source in (("baseline", args.baseline), ("candidate", args.candidate)):
            final_identity = identity(source)
            report[variant + "_final"] = final_identity
            if any(final_identity[key] != report[variant][key] for key in ("commit", "production_content_sha256")):
                report["status"] = "indeterminate_source_changed"
        if sha256(Path(__file__).read_bytes()).hexdigest() != report["environment"]["harness_sha256"]:
            report["status"] = "indeterminate_harness_changed"
    except BaseException as exc:
        report.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        save(args.output / "report.json", report)


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture-exporter", action="store_true")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--source", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--candidate", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--results-root", type=Path)
    parser.add_argument("--run-id")
    parser.add_argument("--prometheus-url")
    parser.add_argument("--end-ms", type=int)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--cycles", type=int, default=8)
    parser.add_argument("--refresh-seconds", type=float, default=1)
    args = parser.parse_args()
    for name in ("baseline", "candidate", "results_root", "source", "output"):
        value = getattr(args, name)
        if value is not None:
            setattr(args, name, value.expanduser().resolve())
    if not args.fixture_exporter:
        required = ("source", "results_root", "prometheus_url") if args.worker else (
            "baseline", "results_root", "run_id", "prometheus_url", "end_ms", "output")
        missing = [name for name in required if getattr(args, name) is None]
        if missing:
            parser.error("missing " + ", ".join("--" + name.replace("_", "-") for name in missing))
    if args.rounds < 1 or args.cycles < 1 or not math.isfinite(args.refresh_seconds) or args.refresh_seconds <= 0:
        parser.error("rounds/cycles/refresh-seconds must be positive")
    return args


if __name__ == "__main__":
    options = arguments()
    asyncio.run(fixture_exporter() if options.fixture_exporter else worker(options) if options.worker else run(options))
