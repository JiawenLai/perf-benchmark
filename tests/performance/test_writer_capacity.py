import asyncio
from threading import Event

import pytest

from benchmarks.writer_capacity import configure
from perf_benchmark.pipeline.results.async_writer import AsyncBatchWriter


@pytest.mark.parametrize("threshold", [1, 3, 7])
async def test_experiment_counts_and_wakes_at_independent_threshold(threshold):
    entered, release = Event(), Event()

    class Backend:
        def open(self):
            pass

        def write_batch(self, items):
            entered.set()
            assert release.wait(3)

        def close(self):
            pass

    writer = AsyncBatchWriter(Backend(), batch_size=1)
    await writer.start()
    source = configure(writer, 8, threshold, diagnostics=True)
    try:
        writer.submit_many(tuple(range(8)))
        assert await asyncio.to_thread(entered.wait, 1)
        waiting = asyncio.create_task(writer.wait_for_headroom())
        await asyncio.sleep(0)
        assert not waiting.done()
        assert source()["submitted"] == 8
        assert source()["waiting"] == 1
        release.set()
        await asyncio.wait_for(waiting, 1)
        await writer.flush()
        assert source()["written"] == 8
        assert source()["waiting"] == 0
        assert source()["outstanding"] == 0
    finally:
        release.set()
        await writer.close()


def test_experiment_rejects_invalid_threshold():
    with pytest.raises(ValueError):
        configure(None, 8, 9)
