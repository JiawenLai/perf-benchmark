"""Benchmark-only capacity experiments; never imported by production runs."""
from threading import Lock
from time import perf_counter


def configure(writer, capacity, headroom, *, diagnostics=False):
    if capacity < 1 or not 1 <= headroom <= capacity:
        raise ValueError("require 1 <= headroom <= capacity")
    with writer.queue.mutex:
        if writer.queue.unfinished_tasks:
            raise ValueError("configure writer before submitting records")
        writer.queue.maxsize = capacity
    lock = Lock()
    stats = dict(submitted=0, written=0, batches=0, batch_seconds=0.0,
                 wait_calls=0, waiting=0, waiter_seconds=0.0)

    async def wait():
        started = None
        try:
            while True:
                writer._raise_error()
                if writer.closed:
                    raise RuntimeError("batch writer is closed")
                if writer.queue.unfinished_tasks < headroom:
                    return
                if diagnostics and started is None:
                    started = perf_counter()
                    with lock:
                        stats["wait_calls"] += 1
                        stats["waiting"] += 1
                writer.headroom.clear()
                await writer.headroom.wait()
        finally:
            if started is not None:
                with lock:
                    stats["waiting"] -= 1
                    stats["waiter_seconds"] += perf_counter() - started

    # Keep notification and admission thresholds identical while varying them
    # independently from capacity. Error notifications must never be filtered.
    original_wake = writer._wake_waiters
    original_write = writer._write
    original_submit = writer.submit_many
    original_execute = writer._execute

    def wake():
        if writer.error or writer.rejection or writer.closed or writer.queue.unfinished_tasks < headroom:
            original_wake()

    def wake_above_default_threshold():
        if writer.queue.unfinished_tasks >= max(1, capacity // 4):
            wake()

    def execute(command):
        original_execute(command)
        wake_above_default_threshold()

    def write(batch):
        started = perf_counter() if diagnostics else 0
        original_write(batch)
        if diagnostics:
            with lock:
                stats["batches"] += 1
                stats["batch_seconds"] += perf_counter() - started
                if writer.error is None:
                    stats["written"] += len(batch)
        wake_above_default_threshold()

    def submit(items):
        original_submit(items)
        with lock:
            stats["submitted"] += len(items)

    writer._wake_waiters = wake
    writer._execute = execute
    writer.wait_for_headroom = wait
    writer._write = write
    if diagnostics:
        writer.submit_many = submit

    def snapshot():
        with lock:
            return dict(stats, outstanding=writer.queue.unfinished_tasks,
                        queued=writer.queue.qsize())

    return snapshot
