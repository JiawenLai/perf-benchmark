"""Process-isolated Grafana-equivalent result queries every five seconds.

Measures query interference separately from browser rendering. Uses the production
HTTP service and its bounded reader pool against the live benchmark SQLite/WAL.
"""

import asyncio
import json
import signal
import sys
from time import monotonic

from aiohttp import ClientSession, ClientTimeout, web

from perf_benchmark.app.results import create_app


async def main(root, run_id):
    runner = web.AppRunner(create_app(root), access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    stop = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    stats = {"cycles": 0, "requests": 0, "errors": [], "max_cycle_ms": 0.0,
             "max_timeline_requests": 0, "max_timeline_outputs": 0}
    print("ready", flush=True)
    async with ClientSession(timeout=ClientTimeout(total=4)) as client:
        async def fetch(path):
            try:
                async with client.get(f"http://127.0.0.1:{port}/api/runs" + path) as response:
                    response.raise_for_status()
                    if "/timeline?" in path:
                        payload = await response.json()
                        stats["max_timeline_requests"] = max(stats["max_timeline_requests"], len(payload["coverage"]))
                        stats["max_timeline_outputs"] = max(stats["max_timeline_outputs"], len(payload["outputs"]))
                    else:
                        await response.read()
                stats["requests"] += 1
            except Exception as exc:
                stats["errors"].append(type(exc).__name__)

        while not stop.is_set():
            start = monotonic()
            paths = ["", f"/{run_id}", *(f"/{run_id}/{name}" for name in
                     ("trials", "metrics", "annotations", "requests?offset=0&page_size=50", "groups"))]
            paths += [f"/{run_id}/timeline?timeline_page=1"] * 4
            paths += [f"/{run_id}/series?metric={metric}&statistics=am,p99,value" for metric in (
                "ttft", "tpot", "itl", "e2e", "input_tokens", "output_tokens", "prefill_throughput",
                "decode_throughput", "workload_total", "actual_in_flight_concurrency",
                "output_tokens_per_event_estimate", "speculative_acceptance_proxy",
            )]
            await asyncio.gather(*(fetch(path) for path in paths))
            stats["cycles"] += 1
            stats["max_cycle_ms"] = max(stats["max_cycle_ms"], (monotonic() - start) * 1000)
            try:
                await asyncio.wait_for(stop.wait(), max(0, 5 - (monotonic() - start)))
            except TimeoutError:
                pass
    await runner.cleanup()
    print(json.dumps(stats), flush=True)


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
