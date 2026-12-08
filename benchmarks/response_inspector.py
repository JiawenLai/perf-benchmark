"""Paired OpenQA runs against isolated local SSE and judge processes."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import contextmanager
import json
import multiprocessing as mp
import os
from pathlib import Path
import resource
import statistics
import time

from aiohttp import web
from aiohttp.test_utils import TestServer
import psutil

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
ORDER = ("1-off", "1-on", "2-on", "2-off", "3-off", "3-on")
COUNT, CONCURRENCY = 512, 16
FIRST_MS, INTERVAL_MS = 50, 10
WORDS = "A week has seven days and each day of the week has exactly twenty four hours".split()
CTX = mp.get_context("spawn")


def save(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


async def router(request):
    if not (await request.json())["stream"]:
        raise web.HTTPBadRequest()
    response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
    await response.prepare(request)
    for index, word in enumerate(WORDS):
        await asyncio.sleep((INTERVAL_MS if index else FIRST_MS) / 1000)
        frame = {"choices": [{"index": 0, "delta": {"content": (" " if index else "") + word}}]}
        await response.write(f"data: {json.dumps(frame)}\n\n".encode())
    end = {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
           "usage": {"prompt_tokens": 8, "completion_tokens": len(WORDS)}}
    await response.write(f"data: {json.dumps(end)}\n\ndata: [DONE]\n\n".encode())
    return response


async def judge(request):
    if (await request.json())["messages"][1]["content"] != " ".join(WORDS):
        raise web.HTTPBadRequest()
    verdict = json.dumps({"has_issue": False, "confidence": 0.99})
    return web.json_response({"choices": [{"finish_reason": "stop", "message": {"content": verdict}}]})


def serve(handler, pipe, log):
    async def main():
        app = web.Application()
        app.router.add_post("/v1/chat/completions", handler)
        async with TestServer(app) as server:
            pipe.send(str(server.make_url("")).rstrip("/"))
            await asyncio.Event().wait()

    with log.open("w") as stream:
        os.dup2(stream.fileno(), 2)
        asyncio.run(main())


@contextmanager
def mock(handler, output):
    parent, child = CTX.Pipe(duplex=False)
    server = CTX.Process(target=serve, args=(handler, child, output / f"{handler.__name__}.log"))
    server.start()
    child.close()
    try:
        if not parent.poll(20):
            raise TimeoutError(f"{handler.__name__} startup timed out")
        yield parent.recv()
    finally:
        parent.close()
        server.terminate()
        server.join()


def cpu_seconds():
    return time.process_time() + sum(resource.getrusage(resource.RUSAGE_CHILDREN)[:2])


def client(directory, target, judge_url):
    with (directory / "client.log").open("w") as log:
        os.dup2(log.fileno(), 1)
        os.dup2(log.fileno(), 2)
    from perf_benchmark.app.config import load_config
    from perf_benchmark.pipeline.coordinator import Coordinator
    from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader

    config, base = load_config(EXAMPLES / "openqa-sample.yaml")
    config["observation"] = {"enabled": False}
    pipeline = config["pipeline"]
    pipeline["loader"]["settings"]["cache_dir"] = str(directory / "cache")
    pipeline["executor"]["settings"]["base_url"] = target
    pipeline["scheduler"]["settings"].update(
        max_concurrency=CONCURRENCY, stop={"session_count": COUNT}, on_exhausted="cycle")
    db = directory / "results.sqlite"
    saver = pipeline["saver"]["settings"]
    saver["path"] = str(db)
    enabled = directory.name.endswith("-on")
    if enabled:
        saver["body_store"] = {"enabled": True, "queue_records": 256}
        pipeline["exporter"]["plugins"] = [{"plugin": "response-inspector", "settings": {
            "modelid": "mock-judge", "url": judge_url + "/v1/chat/completions", "apikey": "mock",
            "concurrency": 16, "delete_after_inspection": True,
        }}]
    save(directory / "config.json", config)
    start, cpu = time.monotonic(), cpu_seconds()
    run = asyncio.run(Coordinator().execute(config, base_dir=base, run_id=directory.name))
    row = {"client_wall_s": time.monotonic() - start, "client_cpu_s": cpu_seconds() - cpu}
    reader = SQLiteResultReader(db)
    trial, = reader.trials(run.id)
    points = reader.metric_points(run.id, scope="trial", scope_id=trial["trial_id"], window="overall")
    for key in ("succeeded", "failed", "cancelled", "workload_rps", "workload_completion",
                "window_duration", "total_completion_tokens"):
        row[key] = points[key]["statistics"]["value"]
    for key in ("itl", "ttft", "e2e"):
        for stat in ("am", "p50", "p95", "p99"):
            row[f"{key}_{stat}_ms"] = points[key]["statistics"][stat] * (1 if key == "itl" else 1000)
    summary = reader.inspection_summary(run.id)
    save(directory / "inspection.json", summary)
    store = directory / "response-bodies"
    if enabled:
        row["coverage"] = summary["coverage"]
        row["retained_bodies"] = sum(1 for _ in store.glob("*/*.txt"))
    save(directory / "metrics.json", row)
    if (run.status != "succeeded" or row["succeeded"] != COUNT or row["failed"] or row["cancelled"]
            or row["total_completion_tokens"] != COUNT * len(WORDS)):
        raise RuntimeError("incomplete target workload")
    if enabled and (row["coverage"] != 1 or summary["pass_count"] != COUNT):
        raise RuntimeError("incomplete inspection")
    if enabled and (row["retained_bodies"] or not (store / "index.sqlite").is_file()):
        raise RuntimeError("unexpected body store after successful inspection")
    if not enabled and store.exists():
        raise RuntimeError("unexpected body store")


def run_once(directory, target, judge_url):
    directory.mkdir()
    proc = CTX.Process(target=client, args=(directory, target, judge_url))
    proc.start()
    root = psutil.Process(proc.pid)
    peak = 0
    try:
        while proc.is_alive():
            try:
                rss = sum(p.memory_info().rss for p in [root, *root.children(recursive=True)])
                peak = max(peak, rss)
            except psutil.NoSuchProcess:
                pass
            proc.join(0.05)
    finally:
        if proc.is_alive():
            proc.terminate()
        proc.join()
    record = {"run": directory.name, "exit": proc.exitcode, "client_tree_peak_mib": peak / 2**20}
    metrics = directory / "metrics.json"
    if metrics.exists():
        record.update(json.loads(metrics.read_text()))
    save(directory / "result.json", record)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--smoke", action="store_true", help="one off run only")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    order = ORDER[:1] if args.smoke else ORDER
    if any(output.iterdir()):
        parser.error("output directory must be empty")
    save(output / "plan.json", {"order": order, "requests": COUNT, "concurrency": CONCURRENCY,
                                "first_ms": FIRST_MS, "interval_ms": INTERVAL_MS, "words": WORDS})
    rows = []
    with mock(router, output) as target, mock(judge, output) as judge_url:
        for name in order:
            rows.append(run_once(output / name, target, judge_url))
            print(rows[-1], flush=True)
    report = {"runs": rows, "medians": {}}
    failed = any(r["exit"] for r in rows)
    if not failed and not args.smoke:
        for mode in ("off", "on"):
            group = [r for r in rows if r["run"].endswith(mode)]
            report["medians"][mode] = {key: statistics.median(r[key] for r in group)
                                       for key in group[0] if key not in {"run", "exit"}}
    save(output / "summary.json", report)
    print(output / "summary.json")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
