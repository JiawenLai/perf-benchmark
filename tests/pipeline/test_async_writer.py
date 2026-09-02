import asyncio
import time

import pytest

from perf_benchmark.pipeline.async_writer import (
    AsyncBatchWriter,
    BatchWriterOverloaded,
)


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
