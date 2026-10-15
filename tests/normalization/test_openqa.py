
from perf_benchmark.pipeline.context import NormalizationContext
import json
from hashlib import sha256

import pyarrow as pa

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.contracts.normalization import NORMALIZED_SCHEMA
from perf_benchmark.pipeline.preparation.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.preparation.streaming import NormalizationHost
from perf_benchmark.plugins.normalization.openqa import (
    OpenQANormalization,
    parse_settings,
)


class _Source:
    def __init__(self, records):
        self.records = records
        self.fingerprint = sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()

    @property
    def schema(self):
        return pa.schema(
            [
                pa.field("id", pa.string()),
                pa.field("question", pa.string()),
                pa.field("chatgpt_answers", pa.list_(pa.string())),
                pa.field(SOURCE_ORDER_COLUMN, pa.int64(), False),
            ]
        )

    async def batches(self):
        rows = [{**record, SOURCE_ORDER_COLUMN: index} for index, record in enumerate(self.records)]
        yield pa.RecordBatch.from_pylist(rows, schema=self.schema)

    async def close(self):
        pass


async def test_normalization_reads_one_source_ref_and_writes_canonical_payload(
    tokenizer_path,
    run_context,
) -> None:
    records = [
        {
            "id": "sample",
            "question": "one two three",
            "chatgpt_answers": ["short answer"],
        },
        {
            "id": "sample-2",
            "question": "four five six",
            "chatgpt_answers": ["other answer"],
        },
    ]
    source = _Source(records)
    run = Run(name="normalization")
    ctx = run_context(
        "normalization",
        {"tokenizer_path": str(tokenizer_path)},
        run,
    )
    plugin_ctx = NormalizationContext(ctx.base_dir, ctx.cancellation)

    host = NormalizationHost(
        OpenQANormalization(parse_settings({"tokenizer_path": str(tokenizer_path)})),
        payloads=ctx.payloads,
        events=ctx.events,
    )
    batches = [batch async for batch in host.transform(source, plugin_ctx)]
    rows = batches[0].to_pylist()
    ctx.payloads.seal()
    first = bytes(
        ctx.payloads.view(
            PayloadRef(
                rows[0]["request_payload_offset"],
                rows[0]["request_payload_bytes"],
            )
        )
    )

    assert batches[0].schema.equals(NORMALIZED_SCHEMA)
    assert rows[0]["session_id"] == "sample"
    assert rows[0]["estimated_input_tokens"] == 3
    assert rows[0]["reference_output_tokens"] == 2
    assert json.loads(first) == {
        "messages": [{"role": "user", "content": "one two three"}],
    }
    assert "question" not in batches[0].schema.names
    assert "chatgpt_answers" not in batches[0].schema.names
    assert run.event_counts["normalization.batch.completed"] == 1
