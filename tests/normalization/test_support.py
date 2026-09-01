from __future__ import annotations

import asyncio
import json
import threading

import pyarrow as pa

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.pipeline.payloads import CHUNK_BYTES
from perf_benchmark.pipeline.payloads import PayloadRef
from perf_benchmark.plugins.normalization._support import (
    AdapterNormalization,
    Draft,
    json_chunks,
)


async def test_json_chunks_coalesces_encoder_fragments_without_changing_json() -> None:
    value = {"items": list(range(20_000)), "text": "中文" * 20_000}

    chunks = [chunk async for chunk in json_chunks(value)]

    assert all(0 < len(chunk) <= CHUNK_BYTES for chunk in chunks)
    assert all(len(chunk) == CHUNK_BYTES for chunk in chunks[:-1])
    assert json.loads(b"".join(chunks)) == value


async def test_json_chunks_emits_small_fragment_heavy_value_once() -> None:
    value = [0] * 10_000

    chunks = [chunk async for chunk in json_chunks(value)]

    assert len(chunks) == 1
    assert json.loads(chunks[0]) == value


async def test_next_batch_prepares_while_current_payloads_commit_in_order(
    stage_context,
) -> None:
    second_prepared = threading.Event()

    class Source:
        async def batches(self):
            for source_order in (0, 1):
                yield pa.RecordBatch.from_pylist([{
                    "value": str(source_order),
                    "input_tokens": 1,
                    "output_tokens": 1,
                    SOURCE_ORDER_COLUMN: source_order,
                }])

    class Normalization(AdapterNormalization):
        def normalize_record(self, record, source_order, settings):
            del settings
            if source_order == 1:
                second_prepared.set()
            yield Draft(
                f"session-{source_order}",
                f"turn-{source_order}",
                0,
                {"value": record["value"]},
                0,
                0,
            )

    class SlowPayloads:
        def __init__(self):
            self.offset = 0
            self.calls = 0

        async def append_many(self, payloads):
            self.calls += 1
            if self.calls == 1:
                assert await asyncio.to_thread(
                    second_prepared.wait,
                    1,
                )
            refs = []
            for payload in payloads:
                data = b"".join([chunk async for chunk in payload])
                refs.append(PayloadRef(
                    f"request:{self.offset}:{len(data)}",
                    len(data),
                ))
                self.offset += len(data)
            return tuple(refs)

    run = Run(name="pipelined-normalization")
    ctx = stage_context("normalization", {}, run)
    ctx.run.payloads = SlowPayloads()

    rows = []
    async for batch in Normalization().transform(Source(), run, ctx):
        rows.extend(batch.to_pylist())

    assert [row["source_order"] for row in rows] == [0, 1]


async def test_closing_normalization_stops_pending_source_and_worker(
    stage_context,
) -> None:
    source_closed = asyncio.Event()

    class Source:
        async def batches(self):
            try:
                yield pa.RecordBatch.from_pylist([
                    {
                        "value": str(source_order),
                        "input_tokens": 1,
                        "output_tokens": 1,
                        SOURCE_ORDER_COLUMN: source_order,
                    }
                    for source_order in (0, 1)
                ])
                await asyncio.Event().wait()
            finally:
                source_closed.set()

    class Normalization(AdapterNormalization):
        def normalize_record(self, record, source_order, settings):
            del settings
            yield Draft(
                f"session-{source_order}",
                f"turn-{source_order}",
                0,
                {"value": record["value"]},
                1,
                1,
            )

    run = Run(name="close-normalization")
    ctx = stage_context("normalization", {}, run)
    stream = Normalization().transform(Source(), run, ctx)

    batch = await anext(stream)
    assert batch.num_rows == 2
    await stream.aclose()

    await asyncio.wait_for(source_closed.wait(), 1)
    await ctx.run.payloads.close()
