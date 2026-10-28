"""Exercise real Observation discovery, scraping and the product monitor API.

Prepare by default; --run explicitly sends a separate 45-second diagnostic load.
The caller owns Alloy/Prometheus and GPU exporter deployment. No mock telemetry
or alternative GPU parser is supplied here.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from time import monotonic

import aiohttp
from aiohttp import web
from prometheus_client.parser import text_string_to_metric_families
import yaml


SERVICE_METRICS = {
    "sglang": ("sglang:num_running_reqs", "sglang:num_queue_reqs"),
    "vllm": ("vllm:num_requests_running", "vllm:num_requests_waiting"),
}
GPU_METRICS = (
    "DCGM_FI_DEV_GPU_UTIL",
    "DCGM_FI_DEV_FB_USED",
    "DCGM_FI_DEV_POWER_USAGE",
)


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def utc():
    return datetime.now(timezone.utc).isoformat()


async def fetch(client, url, *, params=None):
    async with client.get(url, params=params) as response:
        response.raise_for_status()
        payload = await response.read()
        if len(payload) > 8 * 1024 * 1024:
            raise ValueError("diagnostic response exceeds 8 MiB")
        return payload


async def preflight(client, args, output):
    checks = {}
    for name, address, expected in (
        ("service", args.metrics_address, SERVICE_METRICS[args.engine]),
        ("gpu", args.gpu_address, GPU_METRICS),
    ):
        try:
            payload = await fetch(client, "http://" + address + "/metrics")
            (output / (name + ".metrics.txt")).write_bytes(payload)
            samples = [sample for family in text_string_to_metric_families(payload.decode())
                       for sample in family.samples]
            names = {sample.name for sample in samples}
            missing = sorted(set(expected) - names)
            checks[name] = {"address": address, "missing": missing,
                            "sample_count": len(samples), "passed": not missing}
            if name == "gpu":
                relevant = [sample for sample in samples if sample.name in expected]
                checks[name]["identities"] = sorted({
                    (sample.labels.get("gpu", ""), sample.labels.get("UUID", ""))
                    for sample in relevant
                })
                checks[name]["passed"] &= all(sample.labels.get("gpu") for sample in relevant)
        except Exception as exc:
            checks[name] = {"passed": False, "error_type": type(exc).__name__, "error": str(exc)}
    try:
        payload = await fetch(client, args.prometheus.rstrip("/") + "/api/v1/query",
                              params={"query": "up"})
        (output / "prometheus-preflight.json").write_bytes(payload)
        checks["prometheus"] = {"passed": json.loads(payload).get("status") == "success"}
    except Exception as exc:
        checks["prometheus"] = {"passed": False, "error_type": type(exc).__name__, "error": str(exc)}
    save(output / "preflight.json", checks)
    return all(check["passed"] for check in checks.values())


def summarize_monitor(payload):
    return {group["group"]: {
        "state": group["state"],
        "series": [{
            "metric": row["metric"],
            "available_evaluations": row["available_evaluations"],
            "identity": row["identity"],
            "sample_time_basis": row["sample_time_basis"],
            "latest_value": row["value"],
            "latest_state": row["state"],
        } for row in group["series"]],
    } for group in payload["items"]}


async def validate(args):
    from perf_benchmark.app.config import load_config
    from perf_benchmark.app.results import create_app
    from perf_benchmark.core.observation import ObservationSettings

    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    config, base_dir = load_config(args.config)
    if config["pipeline"]["scheduler"]["plugin"] != "turn-closed-loop":
        raise ValueError("use a turn-closed-loop config for this separate diagnostic run")
    config["name"] = args.engine + "-real-observation-validation"
    config["pipeline"]["scheduler"]["settings"] = {
        "max_concurrency": 1,
        "stop": {"duration_s": args.duration},
        "on_exhausted": "cycle",
    }
    config["pipeline"]["saver"] = {
        "plugin": "sqlite", "settings": {"path": str(output / "results.db")},
    }
    config["pipeline"]["exporter"] = {}
    config["observation"] = {
        "enabled": True, "trace_mode": "benchmark", "trace_export": False,
        "host": "0.0.0.0", "port": 0,
        "discovery_dir": str(args.discovery_dir.resolve()),
        "advertise_host": args.advertise_host,
        "poll_seconds": 1,
        "targets": {
            "engines": [{"address": args.metrics_address, "service_name": args.engine,
                         "engine": args.engine, "version": args.engine_version}],
            "gpu": [{"address": args.gpu_address, "service_name": "dcgm"}],
        },
    }
    ObservationSettings.parse(config["observation"], base_dir=base_dir)
    prepared = output / "observation.yaml"
    prepared.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False))
    report = {
        "started_at": utc(), "status": "prepared", "engine": args.engine,
        "duration_s": args.duration, "base_dir": str(base_dir),
        "source_config": str(args.config.resolve()),
        "config": str(prepared), "load_sent": False,
        "scope": "separate diagnostic functional run; not an overhead or engine-performance comparison",
        "monitor_samples": [], "discovery": [],
    }
    save(output / "report.json", report)
    if not args.run:
        print(output / "report.json")
        return 0

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as client:
        if not await preflight(client, args, output):
            report.update(status="preflight_failed", finished_at=utc())
            save(output / "report.json", report)
            print(output / "report.json")
            return 1
        app_runner = web.AppRunner(create_app(output, prometheus_url=args.prometheus), access_log=None)
        await app_runner.setup()
        site = web.TCPSite(app_runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        process = None
        seen = set()
        try:
            with (output / "run.log").open("wb") as log:
                process = await asyncio.create_subprocess_exec(
                    sys.executable, str(Path(__file__).resolve()), "--worker", str(prepared),
                    "--base-dir", str(base_dir), stdout=log, stderr=asyncio.subprocess.STDOUT,
                )
                report["load_sent"] = True
                started = monotonic()
                while process.returncode is None:
                    if monotonic() - started > args.duration + 180:
                        process.terminate()
                        raise TimeoutError("benchmark exceeded duration plus 180s cleanup allowance")
                    listing = json.loads(await fetch(client, base + "/api/runs"))
                    if listing["items"]:
                        run_id = listing["items"][0]["id"]
                        report["run_id"] = run_id
                        for path in args.discovery_dir.glob("*.json"):
                            if path.name not in seen and run_id.encode() in path.read_bytes():
                                copied = output / ("discovery-" + path.name)
                                copied.write_bytes(path.read_bytes())
                                report["discovery"].append(copied.name)
                                seen.add(path.name)
                        number = len(report["monitor_samples"])
                        payload = json.loads(await fetch(client, base + f"/api/runs/{run_id}/monitor"))
                        save(output / f"monitor-{number:03d}.json", payload)
                        report["monitor_samples"].append({"at": utc(), "groups": summarize_monitor(payload)})
                        save(output / "report.json", report)
                    try:
                        await asyncio.wait_for(process.wait(), timeout=2)
                    except TimeoutError:
                        pass
            report["exit_code"] = process.returncode
            run_id = report.get("run_id")
            if run_id:
                for endpoint in ("coverage", "monitor", "trials", "stages", "metrics"):
                    payload = await fetch(client, base + f"/api/runs/{run_id}/{endpoint}")
                    (output / ("final-" + endpoint + ".json")).write_bytes(payload)
            successful = [sample for sample in report["monitor_samples"] if all(
                sample["groups"].get(name, {}).get("state") == "available"
                for name in ("client", "service", "gpu")
            )]
            report["live_samples_with_all_groups"] = len(successful)
            metrics_seen = {kind: {item["metric"] for sample in report["monitor_samples"]
                                  for item in sample["groups"].get(kind, {}).get("series", [])
                                  if item["available_evaluations"] > 0}
                            for kind in ("service", "gpu")}
            report["metrics_seen"] = {kind: sorted(names) for kind, names in metrics_seen.items()}
            passed = (process.returncode == 0 and len(successful) >= 3 and
                      set(SERVICE_METRICS[args.engine]) <= metrics_seen["service"] and
                      set(GPU_METRICS) <= metrics_seen["gpu"] and
                      all(any(name.endswith("." + kind + ".json") for name in seen)
                          for kind in ("benchmark", "engines", "gpu")))
            report["status"] = "passed" if passed else "failed"
            report["discovery_removed"] = all(
                not (args.discovery_dir / name.removeprefix("discovery-")).exists()
                for name in report["discovery"]
            )
            if not report["discovery_removed"]:
                report["status"] = "failed"
        except Exception as exc:
            report.update(status="failed", error_type=type(exc).__name__, error=str(exc))
        finally:
            if process is not None and process.returncode is None:
                process.terminate()
                await process.wait()
            await app_runner.cleanup()
            report["finished_at"] = utc()
            save(output / "report.json", report)
    print(output / "report.json")
    return 0 if report["status"] == "passed" else 1


async def worker(config_path, base_dir):
    from perf_benchmark.app.main import execute_config
    run = await execute_config(yaml.safe_load(config_path.read_text()), base_dir)
    print(json.dumps({"run_id": run.id, "status": run.status}))
    return 0 if run.status == "succeeded" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--base-dir", type=Path, help=argparse.SUPPRESS)
    if "--worker" in sys.argv:
        args = parser.parse_args()
        return asyncio.run(worker(args.worker, args.base_dir))
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--engine", choices=SERVICE_METRICS, required=True)
    parser.add_argument("--engine-version", required=True)
    parser.add_argument("--metrics-address", required=True, help="host:port; HTTP /metrics")
    parser.add_argument("--gpu-address", required=True, help="host:port; DCGM HTTP /metrics")
    parser.add_argument("--prometheus", default="http://127.0.0.1:9090")
    parser.add_argument("--discovery-dir", type=Path, required=True)
    parser.add_argument("--advertise-host", default="host.docker.internal")
    parser.add_argument("--duration", type=float, default=45)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if args.duration < 30:
        parser.error("duration must be at least 30 seconds for 5-second scrape coverage")
    return asyncio.run(validate(args))


if __name__ == "__main__":
    raise SystemExit(main())
