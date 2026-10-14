"""Execution-only 1/2/4-process experiment against one synchronized Go fixture.

No Metrics/Saver throughput or formal Run qualification is claimed. Each child
uses either the native minimum driver or the real Engine with discarded results.
"""
import asyncio
import json
import multiprocessing as mp
from pathlib import Path
import subprocess
import tempfile
import traceback

import aiohttp
import uvloop

from benchmarks.client_saturation import argument_parser, client, fixture_servers, percentile
from benchmarks.process_probe import ProcessProbe
from benchmarks.result_diagnostics import source_identity


def shard_concurrency(total, workers):
    if workers not in (1, 2, 4) or total < workers:
        raise ValueError("workers must be 1/2/4 and no greater than total concurrency")
    quotient, remainder = divmod(total, workers)
    return [quotient + (index < remainder) for index in range(workers)]


def _entry(args, url, pipe):
    async def run():
        async def start_window():
            pipe.send(("ready", None))
            return await asyncio.to_thread(pipe.recv)
        samples = {}
        record = await client(args, url, start_window=start_window, samples=samples)
        return record, samples
    try:
        pipe.send(("result", *uvloop.run(run())))
    except BaseException:
        pipe.send(("error", traceback.format_exc()))
    finally:
        pipe.close()


async def receive(pipe, timeout):
    if not await asyncio.to_thread(pipe.poll, timeout):
        raise TimeoutError("execution worker handshake/completion timed out")
    return pipe.recv()


def summarize(args, window, envelopes, probe):
    records, samples, errors = [], {name: [] for name in ("ttft", "e2e", "loop_lag")}, []
    for index, message in enumerate(envelopes):
        if isinstance(message, BaseException):
            errors.append(f"worker {index}: {message}")
        elif message[0] != "result":
            errors.append(f"worker {index}: {message}")
        else:
            record, values = message[1:]
            records.append(record)
            if record["window_ns"] != window:
                errors.append(f"worker {index}: measurement window mismatch")
            if record.get("fatal") or any(record.get(key, 0) for key in ("failed", "cancelled", "accuracy_errors")):
                errors.append(f"worker {index}: request or cleanup failure")
            for name in samples:
                samples[name].extend(values[name])
    hashes = {row["first_body_sha256"] for row in records}
    if len(hashes) != 1:
        errors.append("worker request body hashes differ or no worker completed")
    return {
        "formal_result_claim": False, "scope": "execution only; no reliable result facts persisted",
        "scenario": args.scenario, "workers": args.workers,
        "total_concurrency": args.concurrency, "shards": shard_concurrency(args.concurrency, args.workers),
        "window_ns": window, "requests_s": sum(row["requests_s"] for row in records),
        "average_http_in_flight": sum(row["average_in_flight"] for row in records),
        "ttft_p99_ms": percentile(samples["ttft"]), "e2e_p99_ms": percentile(samples["e2e"]),
        "loop_lag_p99_ms": percentile(samples["loop_lag"]),
        "latency_aggregation": "pooled request samples; never average worker percentiles",
        "samples": {name: len(values) for name, values in samples.items()},
        "process_measurement": probe, "errors": errors, "worker_results": records,
    }


async def run_team(args, url):
    context = mp.get_context("spawn")
    processes, pipes = [], []
    probe = None
    try:
        for index, concurrency in enumerate(shard_concurrency(args.concurrency, args.workers)):
            import argparse
            child_args = argparse.Namespace(**{**vars(args), "concurrency": concurrency, "repetition": index + 1})
            parent, child = context.Pipe()
            process = context.Process(target=_entry, args=(child_args, url, child))
            processes.append(process)
            pipes.append(parent)
            try:
                process.start()
            finally:
                child.close()
        ready = await asyncio.gather(*(receive(pipe, 60) for pipe in pipes))
        if any(message != ("ready", None) for message in ready):
            raise RuntimeError(f"execution worker startup failed: {ready}")
        probe = ProcessProbe({f"worker_{i}": p.pid for i, p in enumerate(processes)})
        await probe.ready()
        async with aiohttp.ClientSession() as control:
            async with control.post(url + "/control/start", json={"warmup": args.warmup, "duration": args.duration}) as response:
                response.raise_for_status()
                window = await response.json()
        probe.window(window["start"], window["end"])
        for pipe in pipes:
            pipe.send(window)
        timeout = args.warmup + args.duration + 2 * args.chunks / args.rate + 60
        envelopes = await asyncio.gather(*(receive(pipe, timeout) for pipe in pipes), return_exceptions=True)
        measurement = await probe.collect()
        result = summarize(args, window, envelopes, measurement)
        try:
            async with aiohttp.ClientSession() as control:
                async with control.get(url + "/control/stats") as response:
                    response.raise_for_status()
                    result["server"] = await response.json()
        except Exception as exc:
            result["errors"].append(f"fixture final statistics: {exc}")
        for index, process in enumerate(processes):
            await asyncio.to_thread(process.join, 5)
            if process.exitcode != 0:
                result["errors"].append(f"worker {index}: exit code {process.exitcode}")
        return result
    finally:
        for process in processes:
            if process.pid is not None:
                if process.is_alive():
                    process.terminate()
                await asyncio.to_thread(process.join, 5)
                if process.is_alive():
                    process.kill()
                    await asyncio.to_thread(process.join)
        for pipe in pipes:
            pipe.close()
        if probe is not None:
            await probe.close()


def main():
    parser = argument_parser()
    parser.description = __doc__
    parser.set_defaults(identity_mode="prepared")
    parser.add_argument("--workers", type=int, choices=(1, 2, 4), required=True)
    args = parser.parse_args()
    if len(args.concurrency) != 1 or args.scenario not in ("native", "full"):
        parser.error("select one concurrency and native or full scenario")
    args.concurrency = args.concurrency[0]
    if args.concurrency < args.workers or min(args.warmup, args.duration, args.chunks, args.rate, args.repetitions) <= 0:
        parser.error("positive load and concurrency >= workers required")
    if any((args.profile, args.cprofile, args.observation, args.live_tui, args.trace_mode != "benchmark", args.results_refresh,
            args.request_rate is not None,
            args.start_notifications, args.writer_diagnostics, args.fault != "none", args.result_owner != "threads",
            args.writer_capacity != 8192, args.writer_headroom is not None, args.writer_batch_size != 100,
            args.sqlite_checkpoint_pages, args.sqlite_cache_kib)):
        parser.error("worker experiment does not support profiling, observation, faults or result backend overrides")
    if args.identity_mode != "prepared" or args.discard_results not in (None, "all"):
        parser.error("worker experiment requires prepared identities and execution-only results")
    args.discard_results = "all" if args.scenario == "full" else None
    args.identity_mode = "prepared"
    environment = source_identity()
    failed = False
    with tempfile.TemporaryDirectory(prefix="execution-workers-") as directory:
        args.fixture_binary = str(Path(directory) / "fixture")
        subprocess.run(["go", "build", "-mod=readonly", "-trimpath", "-o", args.fixture_binary,
                        str(Path(__file__).with_name("client_saturation_server.go"))],
                       cwd=Path(__file__).parent, check=True)
        for repetition in range(args.repetitions):
            try:
                with fixture_servers(args) as peers:
                    record = uvloop.run(run_team(args, peers["inference"][0]))
            except Exception:
                record = {"formal_result_claim": False, "errors": [traceback.format_exc()]}
            record.update(environment=environment, repetition=repetition + 1,
                          scenario=args.scenario, workers=args.workers, total_concurrency=args.concurrency)
            failed |= bool(record["errors"])
            print(json.dumps(record), flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
