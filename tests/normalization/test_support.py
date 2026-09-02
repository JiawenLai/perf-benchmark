from __future__ import annotations

import json

import pyarrow as pa
import pytest

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.pipeline.payloads import PayloadRef
from perf_benchmark.pipeline.streaming import NORMALIZED_SCHEMA
from perf_benchmark.plugins.normalization._support import AdapterNormalization, Draft


class _Source:
    def __init__(self, rows):
        self.rows = rows

    async def batches(self):
        yield pa.RecordBatch.from_pylist(self.rows)


async def test_normalization_emits_metadata_and_appends_bodies(stage_context) -> None:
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

    run = Run(name="normalization")
    ctx = stage_context("normalization", {}, run)
    source = _Source(
        [
            {"value": "first", SOURCE_ORDER_COLUMN: 0},
            {"value": "second", SOURCE_ORDER_COLUMN: 1},
        ]
    )
    batches = [batch async for batch in Normalization().transform(source, run, ctx)]

    assert len(batches) == 1
    assert batches[0].schema.equals(NORMALIZED_SCHEMA)
    assert not any("body" in name for name in batches[0].schema.names)
    rows = batches[0].to_pylist()
    ctx.payloads.seal()
    payloads = [
        json.loads(
            bytes(
                ctx.payloads.view(
                    PayloadRef(row["request_payload_offset"], row["request_payload_bytes"])
                )
            )
        )
        for row in rows
    ]
    assert payloads == [{"value": "first"}, {"value": "second"}]


async def test_normalization_reports_bad_source_record(stage_context) -> None:
    class Normalization(AdapterNormalization):
        def normalize_record(self, record, source_order, settings):
            del record, source_order, settings
            raise ValueError("bad row")
            yield

    run = Run(name="normalization")
    ctx = stage_context("normalization", {}, run)
    stream = Normalization().transform(
        _Source([{"value": "bad", SOURCE_ORDER_COLUMN: 7}]),
        run,
        ctx,
    )
    with pytest.raises(ValueError, match="bad row"):
        _ = [batch async for batch in stream]
    assert run.event_counts["normalization.record.failed"] == 1
