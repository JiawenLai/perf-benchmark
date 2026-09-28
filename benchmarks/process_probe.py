"""External CPU/RSS sampling for execution-isolation comparisons (requires psutil)."""
from __future__ import annotations

import asyncio
import multiprocessing as mp
import os
from time import perf_counter_ns, sleep

import psutil


def _sample(pipe, targets):
    processes = {name: psutil.Process(pid) for name, pid in targets.items()}
    pipe.send("ready")
    start, end = pipe.recv()
    sleep(max(0, (start - perf_counter_ns()) / 1e9))
    actual_start = perf_counter_ns()
    cpu_start = {name: sum(process.cpu_times()[:2]) for name, process in processes.items()}
    peaks = {name: 0 for name in processes}
    combined_peak = 0
    while perf_counter_ns() < end:
        sizes = {name: process.memory_info().rss for name, process in processes.items()}
        for name, size in sizes.items():
            peaks[name] = max(peaks[name], size)
        combined_peak = max(combined_peak, sum(sizes.values()))
        sleep(max(0, min(.1, (end - perf_counter_ns()) / 1e9)))
    cpu_end = {name: sum(process.cpu_times()[:2]) for name, process in processes.items()}
    actual_end = perf_counter_ns()
    pipe.send({
        "cpu_seconds": {name: max(0, cpu_end[name] - before) for name, before in cpu_start.items()},
        "rss_peak_mib": {name: size / 1024**2 for name, size in peaks.items()},
        "combined_rss_peak_mib": combined_peak / 1024**2,
        "start_lag_ms": (actual_start - start) / 1e6,
        "end_lag_ms": (actual_end - end) / 1e6,
        "actual_duration_s": (actual_end - actual_start) / 1e9,
        "sampling_interval_s": .1,
    })
    pipe.close()


class ProcessProbe:
    def __init__(self, extra_targets=None):
        context = mp.get_context("spawn")
        self.pipe, child = context.Pipe()
        self.process = context.Process(
            target=_sample, args=(child, {"client": os.getpid(), **(extra_targets or {})}),
        )
        self.process.start()
        child.close()
        self.stats = None

    async def ready(self):
        if not await asyncio.to_thread(self.pipe.poll, 10):
            raise TimeoutError("external process probe did not start")
        if self.pipe.recv() != "ready":
            raise RuntimeError("invalid probe handshake")

    def window(self, start, end):
        self.pipe.send((start, end))

    async def collect(self):
        if not await asyncio.to_thread(self.pipe.poll, 10):
            raise TimeoutError("external process probe did not finish")
        self.stats = self.pipe.recv()
        return self.stats

    async def close(self):
        if self.process.is_alive():
            self.process.terminate()
        await asyncio.to_thread(self.process.join, 10)
        if self.process.is_alive():
            self.process.kill()
            await asyncio.to_thread(self.process.join)
        self.pipe.close()
