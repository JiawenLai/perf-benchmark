from __future__ import annotations

from perf_benchmark.pipeline.context import NormalizationContext

import json
from collections.abc import Iterator

import pyarrow as pa
import pytest

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.contracts.normalization import (
    NORMALIZED_SCHEMA,
    RecordNormalizationPlugin,
    TurnDraft,
)
from perf_benchmark.pipeline.preparation.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.preparation.streaming import NormalizationHost


class _Source:
    def __init__(self, rows):
        self.rows = rows

    @property
    def schema(self):
        return pa.RecordBatch.from_pylist(self.rows).schema

    async def close(self):
        pass

    async def batches(self):
        yield pa.RecordBatch.from_pylist(self.rows)


async def test_normalization_emits_metadata_and_appends_bodies(run_context) -> None:
    class Normalization(RecordNormalizationPlugin):
        def normalize_record(self, record, source_order):
            yield TurnDraft(
                f"session-{source_order}",
                f"turn-{source_order}",
                0,
                {"value": record["value"]},
                1,
                1,
            )

    run = Run(name="normalization")
    run_ctx = run_context("normalization", {}, run)
    ctx = NormalizationContext(run_ctx.base_dir, run_ctx.cancellation)
    source = _Source(
        [
            {"value": "first", SOURCE_ORDER_COLUMN: 0},
            {"value": "second", SOURCE_ORDER_COLUMN: 1},
        ]
    )
    host = NormalizationHost(
        Normalization({}), run_id=run.id, payloads=run_ctx.payloads, events=run_ctx.events
    )
    batches = [batch async for batch in host.transform(source, ctx)]

    assert len(batches) == 1
    assert batches[0].schema.equals(NORMALIZED_SCHEMA)
    assert not any("body" in name for name in batches[0].schema.names)
    rows = batches[0].to_pylist()
    run_ctx.payloads.seal()
    payloads = [
        json.loads(
            bytes(
                run_ctx.payloads.view(
                    PayloadRef(row["request_payload_offset"], row["request_payload_bytes"])
                )
            )
        )
        for row in rows
    ]
    assert payloads == [{"value": "first"}, {"value": "second"}]


async def test_normalization_reports_bad_source_record(run_context) -> None:
    class Normalization(RecordNormalizationPlugin):
        def normalize_record(self, record, source_order) -> Iterator[TurnDraft]:
            del record, source_order
            raise ValueError("bad row")

    run = Run(name="normalization")
    run_ctx = run_context("normalization", {}, run)
    ctx = NormalizationContext(run_ctx.base_dir, run_ctx.cancellation)
    stream = NormalizationHost(
        Normalization({}), run_id=run.id, payloads=run_ctx.payloads, events=run_ctx.events
    ).transform(
        _Source([{"value": "bad", SOURCE_ORDER_COLUMN: 7}]), ctx
    )
    with pytest.raises(ValueError, match="bad row"):
        _ = [batch async for batch in stream]
    assert run.event_counts["normalization.record.failed"] == 1
