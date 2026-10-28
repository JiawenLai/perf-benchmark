"""Read-only HTTP checks for the real exporter, service and Alloy scrape chain."""

import argparse
import asyncio
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from time import time

import aiohttp

from observation import GPU_METRICS, SERVICE_METRICS, fetch, preflight, save


async def check(args):
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"started_at": datetime.now(timezone.utc).isoformat(), "load_sent": False,
              "scope": "HTTP scraping only; no inference requests and no fabricated Run identity",
              "prometheus": args.prometheus, "phase_label": args.phase, "metrics": {}}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8), trust_env=False) as client:
        report["direct_preflight_passed"] = await preflight(client, args, args.output)
        selectors = "validation_phase=" + json.dumps(args.phase)
        names = [*GPU_METRICS, *SERVICE_METRICS[args.engine]]
        diagnostics = [name.replace(":", "_") for name in SERVICE_METRICS[args.engine]]
        for name in ["up", *names, *diagnostics]:
            expression = name + "{" + selectors + "}"
            responses = {}
            for kind, query in (("value", expression), ("source_time", "timestamp(" + expression + ")")):
                raw = await fetch(client, args.prometheus.rstrip("/") + "/api/v1/query", params={"query": query})
                (args.output / (name.replace(":", "-") + "-" + kind + ".json")).write_bytes(raw)
                responses[kind] = json.loads(raw)
            samples = responses["value"].get("data", {}).get("result", [])
            times = responses["source_time"].get("data", {}).get("result", [])
            source_times = [float(sample["value"][1]) for sample in times]
            max_age = 15 if name in GPU_METRICS else 30
            finite = all(math.isfinite(float(sample["value"][1])) for sample in samples)
            fresh = bool(source_times) and all(0 <= time() - value <= max_age for value in source_times)
            report["metrics"][name] = {
                "sample_count": len(samples), "finite": finite, "fresh": fresh,
                "source_unixtimes": source_times, "available": bool(samples) and finite and fresh,
                "samples": samples,
                "required": name in names or name == "up",
                "purpose": "required native name" if name in names else
                           "scrape health" if name == "up" else "escaped-name diagnosis only; never a substitute",
            }
        health = report["metrics"]["up"]
        jobs = {sample["metric"].get("job"): float(sample["value"][1]) for sample in health["samples"]}
        report["scrape_jobs"] = jobs
        report["passed"] = (report["direct_preflight_passed"] and all(
            report["metrics"][name]["available"] for name in names
        ) and jobs.get("gpu") == 1 and jobs.get("inference") == 1)
    save(args.output / "report.json", report)
    print(json.dumps({"report": str(args.output / "report.json"), "passed": report["passed"],
                      "unavailable": [name for name in names if not report["metrics"][name]["available"]]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=SERVICE_METRICS, required=True)
    parser.add_argument("--metrics-address", required=True)
    parser.add_argument("--gpu-address", required=True)
    parser.add_argument("--prometheus", default="http://127.0.0.1:19090")
    parser.add_argument("--phase", default="preflight")
    parser.add_argument("--output", type=Path, required=True)
    raise SystemExit(asyncio.run(check(parser.parse_args())))
