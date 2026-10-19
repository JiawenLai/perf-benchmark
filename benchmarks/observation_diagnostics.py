"""Five paired production CLI runs with basic Observer and live monitor viewers.

The independent Go fixture measures client interference, not GPU/model capacity.
Raw SQLite, process samples, HTTP responses, logs and failed rounds stay local.
Run from the candidate environment; --baseline must be a pre-change source tree.
Docker must already contain prom/prometheus:v3.2.1. On Colima pass the verified
host address with --exporter-host (often 192.168.5.2).
"""

import argparse
import asyncio
from contextlib import ExitStack
from hashlib import sha256
import json
import math
import os
from pathlib import Path
from random import Random
import signal
import socket
import sqlite3
from statistics import median
import subprocess
import sys
import time

import aiohttp
import psutil
from prometheus_client.parser import text_string_to_metric_families

from benchmarks.observer_overhead import LIMITS


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _group_is_running(group_id):
    for member in psutil.process_iter():
        try:
            if (os.getpgid(member.pid) == group_id
                    and member.status() not in (psutil.STATUS_ZOMBIE, psutil.STATUS_DEAD)):
                return True
        except (ProcessLookupError, psutil.NoSuchProcess):
            continue
    return False


def stop(process):
    # The group can outlive its leader. An orphan zombie has exited but must
    # be reaped by its new parent; it cannot receive further signals.
    process.poll()
    for group_signal, grace in ((signal.SIGTERM, 15), (signal.SIGKILL, 5)):
        if not _group_is_running(process.pid):
            break
        try:
            os.killpg(process.pid, group_signal)
        except ProcessLookupError:
            break
        except PermissionError:
            if _group_is_running(process.pid):
                raise
            break
        deadline = time.monotonic() + grace
        while _group_is_running(process.pid) and time.monotonic() < deadline:
            process.poll()
            time.sleep(.05)
    if _group_is_running(process.pid):
        raise TimeoutError(f"process group {process.pid} is still running")
    process.wait(timeout=5)


def spawn(stack, command, source, path):
    stdout = stack.enter_context(path.with_suffix(".stdout.log").open("w"))
    stderr = stack.enter_context(path.with_suffix(".stderr.log").open("w"))
    process = subprocess.Popen(command, cwd=source, env={**os.environ, "PYTHONPATH": str(source)},
                               stdout=stdout, stderr=stderr, start_new_session=True)
    stack.callback(stop, process)
    return process


def identity(source):
    code = ("import json,perf_benchmark,perf_benchmark.app.observe,perf_benchmark._native; "
            "print(json.dumps({m.__name__:m.__file__ for m in "
            "(perf_benchmark,perf_benchmark.app.observe,perf_benchmark._native)}))")
    result = subprocess.run([sys.executable, "-c", code], cwd=source,
                            env={**os.environ, "PYTHONPATH": str(source)},
                            check=True, text=True, capture_output=True)
    paths = json.loads(result.stdout)
    assert all(Path(value).is_relative_to(source) for value in paths.values()), paths
    return {"paths": paths, "native_sha256": sha256(Path(paths["perf_benchmark._native"]).read_bytes()).hexdigest(),
            "observation_source_sha256": {name: sha256((source/name).read_bytes()).hexdigest() if (source/name).exists() else None
                for name in ("perf_benchmark/app/observe.py", "perf_benchmark/app/results/monitor.py",
                             "perf_benchmark/app/results/observation.py", "perf_benchmark/app/results/http.py",
                             "perf_benchmark/integrations/observation_export.py",
                             "perf_benchmark/integrations/diagnostic_queries.py")},
            "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip(),
            "diff": subprocess.check_output(["git", "diff", "--stat"], cwd=source, text=True)}


def facts(path):
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as connection:
        connection.row_factory = sqlite3.Row
        run = dict(connection.execute("SELECT * FROM runs").fetchone())
        trials = [dict(row) for row in connection.execute("SELECT * FROM trials")]
        if len(trials) != 1:
            raise ValueError("this paired experiment requires exactly one Trial")
        trial = dict(connection.execute("SELECT * FROM trial_facts").fetchone())
        points = [dict(row) for row in connection.execute(
            "SELECT p.*,json_extract(d.payload,'$.unit') AS unit FROM metric_points p "
            "JOIN metric_definitions d ON p.definition_id=d.id WHERE p.scope='trial' AND p.window='overall'")]
        windows = [dict(row) for row in connection.execute("SELECT * FROM metric_windows WHERE scope='trial' AND window='overall'")]
        records = {table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                   for table in ("attempts", "turns", "sessions")}
        statuses = {table: [tuple(row) for row in connection.execute(f"SELECT status,count(*) FROM {table} GROUP BY status")]
                    for table in ("attempts", "turns", "sessions")}
    return {"run": run, "trials": trials, "trial": trial, "points": points,
            "windows": windows, "counts": records, "statuses": statuses}


def run_identity(path):
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as connection:
            row = connection.execute("SELECT run_id FROM runs").fetchone()
            return row[0] if row else None
    except sqlite3.Error:
        return None  # Startup: schema has not committed yet.


def process_sample(process, results):
    sample = {"at_ns": time.perf_counter_ns(), "unix_ns": time.time_ns(), "processes": [], "errors": []}
    try:
        main = psutil.Process(process.pid)
        members = [(main, "benchmark"), *[(child, "observer" if "perf_benchmark.app.observe" in " ".join(child.cmdline())
                                          else "worker") for child in main.children(recursive=True)],
                   (psutil.Process(results.pid), "results")]
        for member, role in members:
            try:
                with member.oneshot():
                    cpu = member.cpu_times()
                    sample["processes"].append({"pid": member.pid, "created": member.create_time(), "role": role,
                                                "cpu_seconds": cpu.user + cpu.system,
                                                "rss_bytes": member.memory_info().rss,
                                                "fds": member.num_fds(), "threads": member.num_threads()})
            except psutil.Error as exc:
                sample["errors"].append(type(exc).__name__)
    except psutil.Error as exc:
        sample["errors"].append(type(exc).__name__)
    return sample


async def one_round(args, source, variant, number, binary, prometheus, container):
    directory = args.output / f"round-{number:02d}-{variant}"
    directory.mkdir()
    record = {"variant": variant, "round": number, "source": str(source), "errors": [],
              "offered_request_rate": args.request_rate, "required_monitor_groups": ["client"],
              "required_monitor_series": [f"client:{metric}:{process}"
                  for metric in ("cpu_percent", "rss_bytes")
                  for process in ("benchmark", "workers", "benchmark_total", "observer")]}
    if getattr(args, "engine_target", None):
        record["required_monitor_series"].extend("service:" + name for name in (
            "vllm:num_requests_running", "vllm:num_requests_waiting", "sglang:num_running_reqs", "sglang:num_queue_reqs"))
    if getattr(args, "gpu_target", None):
        record["required_monitor_series"].extend("gpu:" + name for name in (
            "DCGM_FI_DEV_GPU_UTIL", "DCGM_FI_DEV_FB_USED"))
        if variant == "candidate":
            record["required_monitor_series"].append("gpu:DCGM_FI_DEV_POWER_USAGE")
    observer_port, results_port = free_port(), free_port()
    discovery = directory / "targets"
    discovery.mkdir()
    database = directory / "results.db"
    body = {"id": "fixture-request", "token_name": "fixture-session", "created": "2026-10-19T00:00:00Z",
            "messages": [{"role": "user", "content": "client observation fixture " * 32, "token_count": 8}]}
    dataset = directory / "dataset.jsonl"
    dataset.write_text(json.dumps(body) + "\n")
    record["dataset_sha256"] = sha256(dataset.read_bytes()).hexdigest()
    samples, diagnostics, responses = [], [], []
    benchmark = None
    run_id = None
    try:
        with ExitStack() as stack:
            fixture_log = stack.enter_context((directory / "fixture.stderr.log").open("w"))
            fixture = subprocess.Popen([str(binary), "-chunks", str(args.chunks), "-rate", str(args.output_rate)],
                                       stdout=subprocess.PIPE, stderr=fixture_log, text=True, start_new_session=True)
            stack.callback(stop, fixture)
            fixture_url = await asyncio.to_thread(fixture.stdout.readline)
            fixture_url = fixture_url.strip()
            assert fixture_url.startswith("http://127.0.0.1:"), fixture_url
            config = {"name": "observation-diagnostics", "seed": 42, "logging": {"level": "WARNING"},
                      "pipeline": {
                          "loader": {"plugin": "hf-datasets", "settings": {"dataset": "json", "data_files": str(dataset),
                                                                     "split": "train", "batch_rows": 128}},
                          "normalization": {"plugin": "openai-messages", "settings": {"multi_turn": False, "live_continuation": False}},
                          "selector": {"plugin": "all", "settings": {}},
                          "executor": {"plugin": "openai-chat", "settings": {"base_url": fixture_url, "model": "benchmark",
                                                                                "stream": True, "connection_scope": "trial",
                                                                                "max_tokens": args.chunks}},
                          "scheduler": {"plugin": "single-turn-open-loop", "settings": {
                              "request_rate": args.request_rate, "max_concurrency": args.concurrency,
                              "max_pending_requests": args.concurrency * 2,
                              "validity": {"window": "overall", "min_duration_s": args.duration,
                                           "max_scheduler_lag_ms": 10, "load_tolerance_ratio": .05},
                              "stop": {"duration_s": args.duration}, "on_exhausted": "cycle"}},
                          "metrics": {"plugin": "standard", "settings": {}},
                          "saver": {"plugin": "sqlite", "settings": {"path": str(database)}}, "exporter": {}},
                      "observation": {"enabled": True, "trace_mode": "benchmark", "host": "0.0.0.0", "port": observer_port,
                                      "discovery_dir": str(discovery), "advertise_host": args.exporter_host}}
            config_path = directory / "run.yaml"
            remote_targets = {}
            for kind, option in (("engines", "engine_target"), ("gpu", "gpu_target")):
                if address := getattr(args, option, None):
                    remote_targets[kind] = [{"address": address, "service_name": f"diagnostic-{kind}-fixture"}]
            if remote_targets:
                config["observation"]["targets"] = remote_targets
                record["required_monitor_groups"].extend("service" if kind == "engines" else "gpu" for kind in remote_targets)
            save(config_path, config)
            cli = [sys.executable, "-m", "perf_benchmark"]
            results = spawn(stack, [*cli, "results", "serve", "--root", str(directory), "--port", str(results_port),
                                    "--prometheus-url", prometheus], source, directory / "service")
            benchmark = spawn(stack, [*cli, "run", str(config_path)], source, directory / "cli")
            record["command"] = [*cli, "run", str(config_path)]
            deadline = time.monotonic() + args.duration + 90
            copied = False
            last_view = 0.0
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as client:
                async def viewer(viewer_id):
                    started = time.perf_counter_ns()
                    try:
                        async with client.get(f"http://127.0.0.1:{results_port}/api/runs/{run_id}/monitor") as response:
                            payload = await response.read()
                            responses.append({"viewer": viewer_id, "at_ns": started, "duration_ms": (time.perf_counter_ns()-started)/1e6,
                                              "status": response.status, "bytes": len(payload), "body": json.loads(payload)})
                    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
                        responses.append({"viewer": viewer_id, "at_ns": started, "error": type(exc).__name__})

                while benchmark.poll() is None and time.monotonic() < deadline:
                    samples.append(await asyncio.to_thread(process_sample, benchmark, results))
                    if run_id is None and database.exists():
                        run_id = await asyncio.to_thread(run_identity, database)
                    if run_id and not copied:
                        target = directory / "prometheus-target.json"
                        scrape_targets = [{"targets": [f"{args.exporter_host}:{observer_port}"],
                                           "labels": {"benchmark_run_id": run_id, "service_name": "perf-benchmark",
                                                      "observer_replay": "0", "job": "perf-benchmark"}}]
                        for kind, targets in remote_targets.items():
                            scrape_targets.extend({"targets": [target["address"]], "labels": {
                                "benchmark_run_id": run_id, "service_name": target["service_name"], "observer_replay": "0",
                                "job": "inference" if kind == "engines" else "gpu"}} for target in targets)
                        save(target, scrape_targets)
                        await asyncio.to_thread(subprocess.run, ["docker", "cp", str(target), container + ":/etc/prometheus/targets-next.json"],
                                                check=True, capture_output=True)
                        await asyncio.to_thread(subprocess.run, ["docker", "exec", container, "mv",
                                                                "/etc/prometheus/targets-next.json", "/etc/prometheus/targets.json"],
                                                check=True, capture_output=True)
                        copied = True
                    if run_id:
                        try:
                            async with client.get(f"http://127.0.0.1:{observer_port}/metrics") as response:
                                text = await response.text()
                            diagnostics.append({"at_ns": time.perf_counter_ns(), "values": [
                                {"name": sample.name, "labels": sample.labels, "value": sample.value}
                                for family in text_string_to_metric_families(text) for sample in family.samples
                                if sample.name in {"perf_benchmark_resource", "perf_benchmark_observation_dropped_total"}]})
                        except (aiohttp.ClientError, asyncio.TimeoutError):
                            pass  # Readiness and shutdown are retained in process/CLI evidence.
                        if time.monotonic() - last_view >= args.refresh_seconds:
                            await asyncio.gather(*(viewer(index) for index in range(args.viewers)))
                            last_view = time.monotonic()
                    await asyncio.sleep(.2)
                async with client.get(prometheus + "/api/v1/targets") as response:
                    save(directory / "prometheus-targets.json", await response.json())
            if benchmark.poll() is None:
                record["errors"].append("CLI timeout")
                stop(benchmark)
            record["exit_code"] = benchmark.returncode
            record["run_id"] = run_id
    except Exception as exc:
        record["errors"].append(f"{type(exc).__name__}: {exc}")
    finally:
        record["run_id"] = run_id
        record["exit_code"] = benchmark.poll() if benchmark is not None else None
        save(directory / "process-samples.json", samples)
        save(directory / "observer-samples.json", diagnostics)
        save(directory / "monitor-responses.json", responses)
    if database.exists():
        try:
            record["facts"] = await asyncio.to_thread(facts, database)
        except (sqlite3.Error, TypeError, ValueError) as exc:
            record["errors"].append(f"facts: {type(exc).__name__}: {exc}")
    record["monitor"] = {"requests": len(responses), "errors": sum(bool(row.get("error")) or row.get("status") != 200 for row in responses),
                         "bytes": sum(row.get("bytes", 0) for row in responses),
                         "latency_ms": {f"p{p}": percentile([row["duration_ms"] for row in responses if "duration_ms" in row], p)
                                        for p in (50, 95, 99)}}
    record["monitor"]["max_series_by_group"] = {kind: max((len(group["series"])
        for response in responses for group in response.get("body", {}).get("items", []) if group.get("group") == kind), default=0)
        for kind in ("client", "service", "gpu")}
    try:
        summarize(record, samples, diagnostics, responses)
    except Exception as exc:
        record["errors"].append(f"summary: {type(exc).__name__}: {exc}")
    finally:
        save(directory / "summary.json", record)
    return record


def percentile(values, percentile_value):
    ordered = sorted(values)
    return ordered[min(len(ordered)-1, math.ceil(len(ordered)*percentile_value/100)-1)] if ordered else None


def summarize(record, samples, diagnostics, responses):
    formal = record.get("facts")
    if not formal:
        return
    points = {(row["metric"], row["statistic"]): row for row in formal["points"]}
    for name, metric, statistic in (("requests_s", "workload_rps", "value"), ("ttft_p99_ms", "ttft", "p99"),
                                    ("tpot_p99_ms", "tpot", "p99"), ("e2e_p99_ms", "e2e", "p99")):
        row = points.get((metric, statistic))
        value = row["value"] if row and row["availability"] == "available" else None
        record[name] = value * 1000 if value is not None and name.endswith("_ms") and row["unit"] == "s" else value
    scheduling = json.loads(formal["trial"]["scheduling_json"])
    record["scheduling"] = scheduling
    start, end = scheduling["offering_started_ns"], scheduling["request_offering_finished_ns"]
    active_responses = [response for response in responses if start <= response["at_ns"] <= end]
    record["monitor"]["measurement_requests"] = len(active_responses)
    record["monitor"]["measurement_available_responses_by_group"] = {kind: sum(
        any(group.get("group") == kind and group.get("state") == "available" and group.get("series")
            for group in response.get("body", {}).get("items", []))
        for response in active_responses) for kind in ("client", "service", "gpu")}
    series_coverage = {}
    for response in active_responses:
        present = set()
        for group in response.get("body", {}).get("items", []):
            for series in group.get("series", []):
                value = series.get("value")
                if series.get("state") not in {"available", "fresh"} or type(value) not in (int, float) or not math.isfinite(value):
                    continue
                key = f"{group['group']}:{series['metric']}"
                if group["group"] == "client":
                    key += ":" + series.get("labels", {}).get("process", "")
                present.add(key)
        for key in present:
            series_coverage[key] = series_coverage.get(key, 0) + 1
    record["monitor"]["measurement_available_responses_by_series"] = series_coverage
    selected = [sample for sample in samples if start <= sample["at_ns"] <= end]
    sampling_errors = [error for sample in selected for error in sample["errors"]]
    actual_duration = (selected[-1]["at_ns"] - selected[0]["at_ns"]) / 1e9 if len(selected) >= 2 else None
    resources = {}
    for role in ("benchmark", "observer", "worker", "results"):
        groups = {}
        memberships = []
        for sample in selected:
            memberships.append({(process["pid"], process["created"]) for process in sample["processes"] if process["role"] == role})
            for process in sample["processes"]:
                if process["role"] == role:
                    groups.setdefault((process["pid"], process["created"]), []).append(process)
        reason = ("insufficient_samples" if len(selected) < 2 or not actual_duration else
                  "member_read_error" if sampling_errors else
                  "membership_changed" if any(members != memberships[0] for members in memberships) else
                  "required_process_missing" if role != "worker" and not groups else
                  "insufficient_process_samples" if any(len(rows) < 2 for rows in groups.values()) else None)
        cpu = sum(rows[-1]["cpu_seconds"] - rows[0]["cpu_seconds"] for rows in groups.values()) if reason is None else None
        resources[role] = {"sampled_cpu_seconds": cpu, "availability": "available" if reason is None else "unavailable", "reason": reason,
                           "actual_interval_seconds": actual_duration,
                           "sampled_cpu_cores": cpu / actual_duration if cpu is not None and actual_duration else None,
                           "sampled_rss_peak_bytes": (max((sum(p["rss_bytes"] for p in row["processes"] if p["role"] == role)
                                                           for row in selected), default=None) if reason is None else None),
                           "fds_first_last": [[rows[0]["fds"], rows[-1]["fds"]] for rows in groups.values()],
                           "threads_first_last": [[rows[0]["threads"], rows[-1]["threads"]] for rows in groups.values()]}
    record["resources"] = resources
    # This is a measured sub-interval, not the full measurement window used by
    # the existing CPU-seconds gate. Keep it visible without inventing coverage.
    record["cpu_seconds"] = None
    record["cpu_seconds_reason"] = "external_samples_do_not_cover_exact_measurement_boundaries"
    record["started_requests_s"] = scheduling["admitted_attempts"] / ((end-start)/1e9)
    lags = [row["value"] * 1000 for sample in diagnostics if start <= sample["at_ns"] <= end
            for row in sample["values"] if row["name"] == "perf_benchmark_resource"
            and row["labels"] == {"process": "benchmark", "metric": "loop_lag_seconds"}]
    record["sampled_loop_lag_p99_ms"] = percentile(lags, 99)
    record["sampling"] = {"count": len(selected), "first_ns": selected[0]["at_ns"] if selected else None,
                           "last_ns": selected[-1]["at_ns"] if selected else None,
                           "covered_fraction": actual_duration / ((end-start)/1e9) if actual_duration else None,
                           "start_gap_ns": selected[0]["at_ns"] - start if selected else None,
                           "end_gap_ns": end - selected[-1]["at_ns"] if selected else None,
                           "errors": sampling_errors,
                           "semantics": "External sampled CPU deltas and RSS; excludes gaps at interval boundaries and lost processes. Loop lag is a sampled Observer gauge, not a complete event distribution."}


def compare(rows):
    comparisons = {"pairs": len(rows)//2, "metrics": {}, "verdict": "indeterminate", "invalid": []}
    if len(rows) < 10:
        comparisons["invalid"].append("fewer than five pairs")
    for row in rows:
        if row["exit_code"] or row["errors"] or row["monitor"]["errors"]:
            comparisons["invalid"].append(f"round {row['round']} {row['variant']}: execution/query error")
        for group in row["required_monitor_groups"]:
            if not row["monitor"]["max_series_by_group"][group]:
                comparisons["invalid"].append(f"round {row['round']} {row['variant']}: monitor did not observe {group} samples")
            if not row["monitor"].get("measurement_available_responses_by_group", {}).get(group):
                comparisons["invalid"].append(f"round {row['round']} {row['variant']}: no available {group} monitor response during load")
        for series in row["required_monitor_series"]:
            if not row["monitor"].get("measurement_available_responses_by_series", {}).get(series):
                comparisons["invalid"].append(f"round {row['round']} {row['variant']}: no available {series} during load")
        if not row.get("facts") or row["facts"]["run"]["status"] != "succeeded":
            comparisons["invalid"].append(f"round {row['round']} {row['variant']}: no successful formal Run")
        elif len(set(row["facts"]["counts"].values())) != 1 or any(
                status != "succeeded" for statuses in row["facts"]["statuses"].values() for status, _ in statuses):
            comparisons["invalid"].append(f"round {row['round']} {row['variant']}: incomplete or failed request facts")
        if row.get("facts"):
            validity = json.loads(row["facts"]["trial"]["validity_json"] or "null")
            if not validity or validity.get("status") != "pass":
                comparisons["invalid"].append(f"round {row['round']} {row['variant']}: load validity is not pass")
        if (row.get("started_requests_s") is None or
                abs(row["started_requests_s"] / row["offered_request_rate"] - 1) > .01):
            comparisons["invalid"].append(f"round {row['round']} {row['variant']}: offered request rate missed 1% gate")
    for metric, limits in LIMITS.items():
        changes = []
        for repetition in sorted({row["round"] for row in rows}):
            pair = {row["variant"]: row for row in rows if row["round"] == repetition}
            left, right = pair["baseline"].get(metric), pair["candidate"].get(metric)
            if left is not None and right is not None and left > 0:
                changes.append((right/left-1)*100)
            else:
                comparisons["invalid"].append(f"round {repetition}: {metric} is unavailable for the paired gate")
        estimates = sorted(median(Random(seed).choices(changes, k=len(changes))) for seed in range(2000)) if changes else []
        value = median(changes) if changes else None
        bounds = [estimates[50], estimates[1949]] if estimates else None
        comparisons["metrics"][metric] = {"paired_changes_percent": changes,
            "median_percent": value, "bootstrap_95pct": bounds, "existing_limits_percent": limits,
            "point_estimate_exceeds_gate": (value is not None and any(
                boundary is not None and (value < boundary if index == 0 else value > boundary)
                for index, boundary in enumerate(limits))),
            "interval_crosses_gate": bool(bounds and any(boundary is not None and bounds[0] <= boundary <= bounds[1]
                                                         for boundary in limits))}
    comparisons["invalid"].append("complete loop-lag distribution unavailable through production CLI; sampled gauge is diagnostic only")
    return comparisons


async def run(args):
    candidate = Path(__file__).resolve().parents[1]
    args.baseline = args.baseline.resolve()
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    source = candidate / "benchmarks/client_saturation_server.go"
    assert source.read_bytes() == (args.baseline / "benchmarks/client_saturation_server.go").read_bytes()
    report = {"conditions": {key: str(value) if isinstance(value, Path) else value for key, value in vars(args).items()},
              "scope": "Production CLI with basic Observer and monitor HTTP viewers; independent paced Go fixture, no real model/GPU claims.",
              "cache_state": "Fresh CLI/Observer/Results processes and fresh transport connections each round; one-row preparation occurs before the scheduler measurement interval.",
              "sources": {"baseline": identity(args.baseline), "candidate": identity(candidate)},
              "fixture_sha256": sha256(source.read_bytes()).hexdigest(),
              "harness_sha256": sha256(Path(__file__).read_bytes()).hexdigest(), "rounds": []}
    assert report["sources"]["baseline"]["native_sha256"] == report["sources"]["candidate"]["native_sha256"]
    binary = args.output / "fixture"
    subprocess.run(["go", "build", "-mod=readonly", "-trimpath", "-o", str(binary), str(source)], cwd=source.parent, check=True)
    config = args.output / "prometheus.yml"
    config.write_text("global:\n  scrape_interval: 1s\nscrape_configs:\n  - job_name: observer\n"
                      "    file_sd_configs:\n      - files: ['/etc/prometheus/targets.json']\n        refresh_interval: 1s\n")
    target = args.output / "targets.json"
    save(target, [])
    container = subprocess.check_output(["docker", "create", "--rm", "--pull=never", "-p", "127.0.0.1::9090", "prom/prometheus:v3.2.1",
                                         "--config.file=/etc/prometheus/prometheus.yml", "--storage.tsdb.retention.time=2h", "--log.level=warn"], text=True).strip()
    try:
        for path in (config, target):
            subprocess.run(["docker", "cp", str(path), container + ":/etc/prometheus/" + path.name], check=True, capture_output=True)
        subprocess.run(["docker", "start", container], check=True, capture_output=True)
        address = subprocess.check_output(["docker", "port", container, "9090/tcp"], text=True).strip()
        report["prometheus"] = {"container": container, "url": "http://"+address, "image": "prom/prometheus:v3.2.1"}
        for number in range(1, args.rounds+1):
            order = ("baseline", "candidate") if number % 2 else ("candidate", "baseline")
            for variant in order:
                source_root = args.baseline if variant == "baseline" else candidate
                report["rounds"].append(await one_round(args, source_root, variant, number, binary, "http://"+address, container))
                save(args.output / "report.json", report)
                print(f"round {number} {variant}: exit={report['rounds'][-1]['exit_code']}", flush=True)
        report["comparison"] = compare(report["rounds"])
        report["sources_after"] = {"baseline": identity(args.baseline), "candidate": identity(candidate)}
        for variant in ("baseline", "candidate"):
            if report["sources"][variant]["observation_source_sha256"] != report["sources_after"][variant]["observation_source_sha256"]:
                report["comparison"]["invalid"].append(f"{variant} observation source changed during experiment")
    finally:
        report["prometheus_logs"] = subprocess.run(["docker", "logs", container], capture_output=True, text=True).stderr
        if not args.keep_prometheus:
            subprocess.run(["docker", "stop", "--time=2", container], check=False, capture_output=True)
        save(args.output / "report.json", report)
    print(str(args.output / "report.json"))
    return int(any(row["exit_code"] or row["errors"] or row["monitor"]["errors"] for row in report["rounds"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--exporter-host", default="host.docker.internal")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--duration", type=float, default=20)
    parser.add_argument("--request-rate", type=float, default=100)
    parser.add_argument("--concurrency", type=int, default=32)
    parser.add_argument("--chunks", type=int, default=8)
    parser.add_argument("--output-rate", type=float, default=200)
    parser.add_argument("--viewers", type=int, choices=(1, 4), default=1)
    parser.add_argument("--refresh-seconds", type=float, default=1)
    parser.add_argument("--keep-prometheus", action="store_true", help="keep TSDB available for a following query-cost experiment")
    parser.add_argument("--engine-target", help="Docker-visible host:port of a controlled service metric fixture")
    parser.add_argument("--gpu-target", help="Docker-visible host:port of a controlled GPU metric fixture")
    arguments = parser.parse_args()
    if arguments.rounds < 5 or min(arguments.duration, arguments.request_rate, arguments.concurrency,
                                    arguments.chunks, arguments.output_rate, arguments.refresh_seconds) <= 0:
        parser.error("at least five paired rounds and positive load settings are required")
    raise SystemExit(asyncio.run(run(arguments)))
