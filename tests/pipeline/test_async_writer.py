import asyncio
import time

from perf_benchmark.pipeline.async_writer import AsyncBatchWriter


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
    await writer.submit("row")
    progressed = False

    async def ticker():
        nonlocal progressed
        await asyncio.sleep(0.01)
        progressed = True

    await asyncio.gather(writer.flush(), ticker())
    await writer.close()

    assert progressed
    assert backend.items == ["row"]
