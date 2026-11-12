"""A body may be deleted only after its corresponding result batch commits."""
import asyncio
from threading import Event

import pytest

from perf_benchmark.pipeline.results.async_writer import AsyncBatchWriter, BatchWriterOverloaded


class Backend:
    def __init__(self, *, fail=False):
        self.entered, self.release = Event(), Event()
        self.rows = []
        self.fail = fail

    def open(self):
        pass

    def write_batch(self, rows):
        self.entered.set()
        assert self.release.wait(5)
        if self.fail:
            raise OSError("test commit failure")
        self.rows.extend(rows)

    def close(self):
        pass


@pytest.mark.asyncio
async def test_receipt_waits_for_its_committed_batch_without_global_flush():
    backend = Backend()
    writer = AsyncBatchWriter(backend)
    await writer.start()
    try:
        receipt = writer.submit_with_receipt("quality-result")
        assert await asyncio.to_thread(backend.entered.wait, 5)
        assert not receipt.done()
        assert backend.rows == []
        backend.release.set()
        await asyncio.wait_for(asyncio.wrap_future(receipt), 5)
        assert backend.rows == ["quality-result"]
    finally:
        backend.release.set()
        await writer.close()


@pytest.mark.asyncio
async def test_failed_batch_and_later_queued_receipts_are_rejected():
    backend = Backend(fail=True)
    writer = AsyncBatchWriter(backend, batch_size=1)
    await writer.start()
    first = writer.submit_with_receipt("first")
    assert await asyncio.to_thread(backend.entered.wait, 5)
    second = writer.submit_with_receipt("second")
    backend.release.set()
    for receipt in (first, second):
        with pytest.raises(OSError, match="test commit failure"):
            await asyncio.wait_for(asyncio.wrap_future(receipt), 5)
    assert backend.rows == []
    with pytest.raises(OSError, match="test commit failure"):
        await writer.close()


@pytest.mark.asyncio
async def test_receipted_records_count_against_capacity_while_processing():
    backend = Backend()
    writer = AsyncBatchWriter(backend, capacity=1, batch_size=1)
    await writer.start()
    receipt = writer.submit_with_receipt("first")
    assert await asyncio.to_thread(backend.entered.wait, 5)
    try:
        with pytest.raises(BatchWriterOverloaded):
            writer.submit_with_receipt("second")
    finally:
        backend.release.set()
        await asyncio.wait_for(asyncio.wrap_future(receipt), 5)
        with pytest.raises(BatchWriterOverloaded):
            await writer.close()
