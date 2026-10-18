from __future__ import annotations

from perf_benchmark.pipeline.context import NormalizationContext

import json
from hashlib import sha256
from collections.abc import Iterator
from unittest.mock import AsyncMock

import pyarrow as pa
import pytest

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.contracts.normalization import (
    NORMALIZED_SCHEMA,
    RecordNormalizationError,
    RecordNormalizationPlugin,
    TurnDraft,
)
from perf_benchmark.pipeline.preparation.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.preparation.streaming import NormalizationHost


class _Source:
    def __init__(self, rows):
        self.rows = rows
        self.fingerprint = sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()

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
        Normalization({}), payloads=run_ctx.payloads, events=run_ctx.events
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
    identity = [json.loads(row["metadata_json"]) for row in rows]
    assert [item["request_id"] for item in identity] == ["session-0", "session-1"]
    assert [item["sample_id"] for item in identity] == ["session-0", "session-1"]


async def test_plugin_cannot_override_quality_request_id(run_context):
    class Normalization(RecordNormalizationPlugin):
        def normalize_record(self, record, source_order):
            yield TurnDraft("session", "turn", 0, {}, 1, 1, metadata={"request_id": "other"})

    run_ctx = run_context("normalization", {}, Run(name="reserved-request-id"))
    host = NormalizationHost(Normalization({}), payloads=run_ctx.payloads, events=run_ctx.events)
    with pytest.raises(ValueError, match="reserved keys: request_id"):
        _ = [batch async for batch in host.transform(
            _Source([{SOURCE_ORDER_COLUMN: 0}]),
            NormalizationContext(run_ctx.base_dir, run_ctx.cancellation),
        )]


async def test_normalization_reports_bad_source_record(run_context) -> None:
    class Normalization(RecordNormalizationPlugin):
        def normalize_record(self, record, source_order) -> Iterator[TurnDraft]:
            del record, source_order
            raise ValueError("bad row")

    run = Run(name="normalization")
    run_ctx = run_context("normalization", {}, run)
    ctx = NormalizationContext(run_ctx.base_dir, run_ctx.cancellation)
    stream = NormalizationHost(
        Normalization({}), payloads=run_ctx.payloads, events=run_ctx.events
    ).transform(
        _Source([{"value": "bad", SOURCE_ORDER_COLUMN: 7}]), ctx
    )
    with pytest.raises(ValueError, match="bad row"):
        _ = [batch async for batch in stream]
    assert run.event_counts["normalization.record.failed"] == 1


@pytest.mark.parametrize("turn_order", [True, -1, 0.5, "0", None])
async def test_invalid_draft_integer_reports_source_record(turn_order, run_context):
    class Normalization(RecordNormalizationPlugin):
        def normalize_record(self, record, source_order):
            yield TurnDraft("session", "turn", turn_order, {}, 0, 0)

    run = Run(name="invalid-draft-integer")
    run_ctx = run_context("normalization", {}, run)
    events = AsyncMock()
    host = NormalizationHost(Normalization({}),
                             payloads=run_ctx.payloads, events=events)
    with pytest.raises(ValueError, match="turn_order_key must be a non-negative integer"):
        _ = [batch async for batch in host.transform(
            _Source([{SOURCE_ORDER_COLUMN: 7}]),
            NormalizationContext(run_ctx.base_dir, run_ctx.cancellation),
        )]
    events.emit.assert_awaited_once()
    assert events.emit.await_args.args == ("normalization.record.failed",)
    assert events.emit.await_args.kwargs["data"]["source_order"] == 7


async def test_source_headers_are_separate_payloads_and_not_plugin_records(run_context):
    class Normalization(RecordNormalizationPlugin):
        def normalize_record(self, record, source_order):
            assert "headers" not in record
            for ordinal in range(2):
                yield TurnDraft(f"s-{source_order}", f"t-{source_order}-{ordinal}", ordinal,
                                {"value": record["value"]}, 1, 1)

    rows = [
        {"value": "first", "headers": {"X-First": "PRIVATE_HEADER_A"}, SOURCE_ORDER_COLUMN: 0},
        {"value": "second", "headers": {"X-Second": "PRIVATE_HEADER_B"}, SOURCE_ORDER_COLUMN: 1},
        {"value": "third", SOURCE_ORDER_COLUMN: 2},
    ]
    run = Run(name="source-headers")
    run_ctx = run_context("normalization", {}, run)
    host = NormalizationHost(Normalization({}),
                             payloads=run_ctx.payloads, events=run_ctx.events)
    batches = [batch async for batch in host.transform(
        _Source(rows), NormalizationContext(run_ctx.base_dir, run_ctx.cancellation))]
    normalized = batches[0].to_pylist()
    run_ctx.payloads.seal()

    def read(row, prefix):
        if row[f"{prefix}_payload_offset"] is None:
            return None
        view = run_ctx.payloads.view(PayloadRef(row[f"{prefix}_payload_offset"], row[f"{prefix}_payload_bytes"]))
        try:
            return json.loads(bytes(view))
        finally:
            view.release()

    assert [read(row, "extra_headers") for row in normalized] == [
        {"X-First": "PRIVATE_HEADER_A"}, {"X-First": "PRIVATE_HEADER_A"},
        {"X-Second": "PRIVATE_HEADER_B"}, {"X-Second": "PRIVATE_HEADER_B"}, None, None,
    ]
    assert [read(row, "request") for row in normalized] == [
        {"value": value} for value in ("first", "first", "second", "second", "third", "third")
    ]
    for secret in ("PRIVATE_HEADER_A", "PRIVATE_HEADER_B"):
        assert secret not in str(normalized)
        assert secret not in str(run)


@pytest.mark.parametrize("headers", [None, {}, {"X-Optional": None}])
async def test_absent_or_null_source_headers_do_not_allocate_header_payload(headers):
    class Normalization(RecordNormalizationPlugin):
        def normalize_record(self, record, source_order):
            assert "headers" not in record
            yield TurnDraft("s", "t", source_order, {"value": record["value"]}, 1, 1)

    batch = pa.RecordBatch.from_pylist([
        {"value": "value", "headers": headers, SOURCE_ORDER_COLUMN: 0},
    ])
    draft, = Normalization({}).normalize_batch(batch)
    assert not draft.extra_headers


@pytest.mark.parametrize("headers", [
    [], ["X-Token"], "PRIVATE_INVALID_HEADER", 1,
    {"X-Token": 1}, {"X-Token": False}, {"X-Token": ["PRIVATE_INVALID_HEADER"]},
    {"X-Token": "PRIVATE_A", "x-token": "PRIVATE_B"},
    {"Content-Type": "PRIVATE_INVALID_HEADER"}, {"HOST": "PRIVATE_INVALID_HEADER"},
    {"content-length": "PRIVATE_INVALID_HEADER"},
    {"Bad\rName": "PRIVATE_INVALID_HEADER"}, {"Bad\nName": "PRIVATE_INVALID_HEADER"},
    {"X-Token": "PRIVATE_INVALID_HEADER\rInjected"},
    {"X-Token": "PRIVATE_INVALID_HEADER\nInjected"},
])
def test_invalid_source_headers_fail_before_source_specific_normalization(headers):
    class Normalization(RecordNormalizationPlugin):
        def normalize_record(self, record, source_order):
            raise AssertionError("invalid headers must fail before the plugin consumes the record")

    batch = pa.RecordBatch.from_pylist([
        {"value": "value", "headers": headers, SOURCE_ORDER_COLUMN: 7},
    ])
    with pytest.raises(RecordNormalizationError) as failure:
        list(Normalization({}).normalize_batch(batch))
    assert isinstance(failure.value.__cause__, (TypeError, ValueError))
    assert "PRIVATE_" not in str(failure.value)
