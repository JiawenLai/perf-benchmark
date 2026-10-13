"""Process-isolated Grafana-equivalent result queries every five seconds.

Measures query interference separately from browser rendering. Uses the production
HTTP service and its bounded reader pool against the live benchmark SQLite/WAL.
"""

import asyncio
import json
import resource
import signal
import sys
from time import monotonic, process_time

from aiohttp import ClientSession, ClientTimeout, web

from perf_benchmark.app.results import create_app


async def main(root, run_id, mode='grafana'):
    runner = web.AppRunner(create_app(root), access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    stop = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    stats = {"cycles": 0, "requests": 0, "errors": [], "max_cycle_ms": 0.0,
             "max_timeline_requests": 0, "max_timeline_outputs": 0}
    selected_turn = None
    started, cpu_started = monotonic(), process_time()
    print("ready", flush=True)
    async with ClientSession(timeout=ClientTimeout(total=4)) as client:
        async def fetch(path):
            nonlocal selected_turn
            try:
                async with client.get(f"http://127.0.0.1:{port}/api/runs" + path) as response:
                    response.raise_for_status()
                    if "/timeline?" in path:
                        payload = await response.json()
                        stats["max_timeline_requests"] = max(stats["max_timeline_requests"], len(payload["coverage"]))
                        stats["max_timeline_outputs"] = max(stats["max_timeline_outputs"], len(payload["outputs"]))
                    elif mode == 'workbench' and '/requests?' in path:
                        payload = await response.json()
                        selected_turn = payload['items'][0]['turn_id'] if payload['items'] else None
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
            if mode == 'workbench':
                # Actual visible Run+request+Attempt+expanded evidence+six charts.
                # Full-sampling output coverage remains measured, not removed.
                paths = ["", f"/{run_id}", *(f"/{run_id}/{name}" for name in (
                    'trials', 'metrics', 'windows', 'statistics', 'evidence', 'stages', 'groups',
                    'requests?offset=0&page_size=50', 'timeline?timeline_page=1',
                )), *(f"/{run_id}/series?metric={metric}&statistics=am,p99,value" for metric in (
                    'ttft', 'tpot', 'itl', 'e2e', 'workload_rps', 'actual_in_flight_concurrency'))]
                slots = asyncio.Semaphore(4)
                async def bounded(path):
                    async with slots:
                        await fetch(path)
                await asyncio.gather(*(bounded(path) for path in paths))
                if selected_turn:
                    await asyncio.gather(*(bounded(f'/{run_id}/{operation}?turn_id={selected_turn}&offset=0&page_size=50')
                                           for operation in ('turn', 'attempts', 'server-evidence')))
            else:
                await asyncio.gather(*(fetch(path) for path in paths))
            stats["cycles"] += 1
            stats["max_cycle_ms"] = max(stats["max_cycle_ms"], (monotonic() - start) * 1000)
            try:
                await asyncio.wait_for(stop.wait(), 5 if mode == 'workbench' else max(0, 5 - (monotonic() - start)))
            except TimeoutError:
                pass
    await runner.cleanup()
    stats.update(cpu_seconds=process_time() - cpu_started,
                 duration_seconds=monotonic() - started,
                 rss_high_water_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss /
                 (1024 * 1024 if sys.platform == 'darwin' else 1024))
    print(json.dumps(stats), flush=True)


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
