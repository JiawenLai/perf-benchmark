import asyncio
import time

import pytest

from perf_benchmark.pipeline.async_writer import (
    AsyncBatchWriter,
    BatchWriterOverloaded,
)


async def test_flush_waits_until_batch_results_are_published() -> None:
    published = []
    publishing = asyncio.Event()
    release = asyncio.Event()

    class Backend:
        def open(self):
            pass

        def write_batch(self, items):
            return tuple(items)

        def close(self):
            pass

    async def publish(result):
        publishing.set()
        await release.wait()
        published.extend(result)

    writer = AsyncBatchWriter(Backend(), capacity=2, publish=publish)
    await writer.start()
    writer.submit("completed turn")
    flushing = asyncio.create_task(writer.flush())
    try:
        await asyncio.wait_for(publishing.wait(), 1)
        assert not flushing.done()
        release.set()
        await asyncio.wait_for(flushing, 1)
        assert published == ["completed turn"]
    finally:
        release.set()
        await flushing
        await writer.close()


async def test_batch_writer_keeps_database_work_off_event_loop() -> None:
    class Backend:
        def __init__(self):
            self.items = []

        def open(self):
            pass

        def write_batch(self, items):
            time.sleep(0.05)
            self.items.extend(items)

        def close(self):
            pass

    backend = Backend()
    writer = AsyncBatchWriter(backend, capacity=2)
    await writer.start()
    writer.submit("row")
    progressed = False

    async def ticker():
        nonlocal progressed
        await asyncio.sleep(0.01)
        progressed = True

    await asyncio.gather(writer.flush(), ticker())
    await writer.close()

    assert progressed
    assert backend.items == ["row"]


async def test_batch_writer_never_waits_when_queue_is_full() -> None:
    class Backend:
        def open(self):
            pass

        def write_batch(self, items):
            pass

        def close(self):
            pass

    writer = AsyncBatchWriter(Backend(), capacity=1)
    await writer.start()
    writer.submit("accepted")
    with pytest.raises(BatchWriterOverloaded, match="measurement is invalid"):
        writer.submit("rejected")
    with pytest.raises(BatchWriterOverloaded):
        await writer.close()


async def test_batch_writer_closes_while_worker_is_idle() -> None:
    class Backend:
        def open(self):
            pass

        def write_batch(self, items):
            pass

        def close(self):
            pass

    writer = AsyncBatchWriter(Backend(), capacity=2)
    await writer.start()
    await asyncio.wait_for(writer.close(), timeout=1)

    assert writer.closed


async def test_overload_counts_records_and_drains_already_accepted_facts() -> None:
    stored, failures = [], []

    class Backend:
        def open(self):
            pass

        def write_batch(self, items):
            stored.extend(items)

        def close(self):
            pass

    writer = AsyncBatchWriter(Backend(), capacity=3, on_error=failures.append)
    await writer.start()
    writer.submit_many((1, 2))
    with pytest.raises(BatchWriterOverloaded):
        writer.submit_many((3, 4))
    with pytest.raises(BatchWriterOverloaded):
        await writer.flush()
    with pytest.raises(BatchWriterOverloaded):
        await writer.close()
    assert stored == [1, 2]
    assert len(failures) == 1


@pytest.mark.parametrize("failure", ["backend", "publish"])
async def test_writer_failure_reaches_flush_and_close_without_hanging(failure):
    stored, closed, failures = [], [], []

    class Backend:
        def open(self):
            pass

        def write_batch(self, items):
            if failure == "backend":
                raise ValueError("backend failed")
            stored.extend(items)
            return items

        def close(self):
            closed.append(True)

    async def publish(items):
        raise ValueError("publish failed")

    writer = AsyncBatchWriter(Backend(), publish=publish, on_error=failures.append)
    await writer.start()
    writer.submit_many((1, 2))
    with pytest.raises(ValueError, match=f"{failure} failed"):
        await asyncio.wait_for(writer.flush(), 1)
    with pytest.raises(ValueError, match=f"{failure} failed"):
        await asyncio.wait_for(writer.close(), 1)
    assert closed == [True]
    assert len(failures) == 1
    assert stored == ([] if failure == "backend" else [1, 2])


async def test_flush_finishes_when_batch_timer_fires_before_its_clock_deadline(monkeypatch):
    stored = []

    class Backend:
        def open(self):
            pass

        def write_batch(self, items):
            stored.extend(items)

        def close(self):
            pass

    writer = AsyncBatchWriter(Backend())
    await writer.start()
    loop = asyncio.get_running_loop()
    call_at = loop.call_at
    fired = asyncio.Event()
    observed = []

    def early_first_timer(when, callback, *args, **kwargs):
        # Drive an early deadline notification without depending on clock resolution.
        handle = call_at(when, callback, *args, **kwargs)
        if not observed:
            observed.append(when)
            handle.cancel()

            def fire():
                observed.append(loop.time())
                callback(*args)
                fired.set()

            loop.call_soon(fire)
        return handle

    flushing = None
    try:
        with monkeypatch.context() as patcher:
            patcher.setattr(loop, "call_at", early_first_timer)
            writer.submit("accepted fact")
            await fired.wait()
        assert observed[1] < observed[0]
        flushing = asyncio.create_task(writer.flush())
        await asyncio.wait_for(asyncio.shield(flushing), 0.5)
        assert stored == ["accepted fact"]
    finally:
        # The pre-fix implementation needs another item to recover its lost wakeup.
        if flushing is not None and not flushing.done():
            writer.submit("test cleanup wakeup")
            await flushing
        await writer.close()
