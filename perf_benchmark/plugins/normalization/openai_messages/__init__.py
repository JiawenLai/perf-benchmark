from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pyarrow as pa

from perf_benchmark.core.lifecycle import NORMALIZATION_BATCH_COMPLETED
from perf_benchmark.pipeline.async_duckdb import AsyncDuckDB
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.pipeline.streaming import CANONICAL_SCHEMA, streaming_settings
from perf_benchmark.plugins.normalization._support import (
    AdapterNormalization,
    Draft,
    parse_created,
    required_text,
    setting_bool,
)


class OpenAIMessagesNormalization(AdapterNormalization):
    requires_tokenizer = False

    def transform(self, source, run, ctx):
        multi_turn = setting_bool(ctx.settings, "multi_turn")
        if setting_bool(ctx.settings, "live_continuation"):
            raise ValueError("openai-messages does not support live_continuation")
        if not multi_turn:
            return super().transform(source, run, ctx)

        async def generate():
            database = AsyncDuckDB(ctx.run.config, "benchmark-openai-messages")
            await database.open()
            await database.execute(_CREATE)
            batch_rows, _, _ = streaming_settings(ctx.run.config)
            pending = []
            try:
                async for row in self.canonical_rows(source, run, ctx, None):
                    pending.append(row)
                    if len(pending) >= batch_rows:
                        await database.insert(
                            "canonical",
                            pa.RecordBatch.from_pylist(pending, schema=CANONICAL_SCHEMA),
                        )
                        pending = []
                if pending:
                    await database.insert(
                        "canonical", pa.RecordBatch.from_pylist(pending, schema=CANONICAL_SCHEMA)
                    )
                count = int(await database.scalar("SELECT count(*) FROM canonical"))
                if count == 0:
                    raise ValueError("normalization received no records")
                ambiguous = int(await database.scalar(_AMBIGUOUS))
                if ambiguous:
                    raise ValueError("openai-messages session has ambiguous created Turn order")
                await database.query(_ORDERED, [], batch_rows)
                while True:
                    batch = await database.next_batch()
                    if batch is None:
                        break
                    output = batch.cast(CANONICAL_SCHEMA)
                    await ctx.run.events.emit(
                        NORMALIZATION_BATCH_COMPLETED,
                        stage="normalization",
                        data={"rows": output.num_rows, "metadata_bytes": output.nbytes},
                    )
                    yield output
            finally:
                await database.close()

        return generate()

    def normalize_record(self, record: Mapping[str, Any], source_order: int,
                         tokenizer, settings: Mapping[str, Any]):
        del tokenizer
        identifier = required_text(record, "id")
        source_session = required_text(record, "token_name")
        created = parse_created(record.get("created"))
        messages = record.get("messages")
        if not isinstance(messages, list) or not messages or not all(
            isinstance(item, Mapping) for item in messages
        ):
            raise ValueError("messages must be a non-empty object array")
        usage = record.get("usage")
        if not isinstance(usage, Mapping):
            raise TypeError("usage must be an object")
        prompt_tokens = _usage(usage, "prompt_tokens")
        completion_tokens = _usage(usage, "completion_tokens")
        request: dict[str, object] = {"messages": messages}
        tools = record.get("tools")
        if tools is not None:
            if not isinstance(tools, list) or not all(isinstance(item, Mapping) for item in tools):
                raise TypeError("tools must be an object array")
            request["tools"] = tools
        if record.get("tool_choice") is not None:
            request["tool_choice"] = record["tool_choice"]
        multi_turn = setting_bool(settings, "multi_turn")
        yield Draft(
            source_session if multi_turn else identifier,
            identifier,
            0,
            request,
            prompt_tokens,
            completion_tokens,
            created_at=created,
            metadata={"source_session_id": source_session},
        )


def _usage(usage: Mapping[str, Any], name: str) -> int:
    value = usage.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"usage.{name} must be a non-negative integer")
    return value


_CREATE = """
CREATE TABLE canonical(
  source_order BIGINT, session_id VARCHAR, turn_id VARCHAR, turn_ordinal INTEGER,
  input_kind VARCHAR, context_mode VARCHAR,
  request_payload_ref VARCHAR, request_payload_bytes BIGINT,
  recorded_response_payload_ref VARCHAR, recorded_response_payload_bytes BIGINT,
  estimated_input_tokens INTEGER, reference_output_tokens INTEGER,
  created_at TIMESTAMPTZ, metadata_json VARCHAR
)
"""
_AMBIGUOUS = """
SELECT count(*) FROM (
  SELECT session_id, created_at FROM canonical
  GROUP BY session_id, created_at HAVING count(*) > 1
)
"""
_ORDERED = """
WITH ranked AS (
  SELECT source_order, session_id, turn_id,
    CAST(row_number() OVER (
      PARTITION BY session_id ORDER BY created_at, source_order
    ) - 1 AS INTEGER) AS turn_ordinal,
    input_kind, context_mode, request_payload_ref, request_payload_bytes,
    recorded_response_payload_ref, recorded_response_payload_bytes,
    estimated_input_tokens, reference_output_tokens, created_at, metadata_json,
    min(source_order) OVER (PARTITION BY session_id) AS session_order
  FROM canonical
)
SELECT * EXCLUDE(session_order) FROM ranked
ORDER BY session_order, session_id, turn_ordinal
"""


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "openai-messages", "normalization", OpenAIMessagesNormalization,
        "Normalize OpenAI message request snapshots",
    ))


__all__ = ["OpenAIMessagesNormalization", "register"]
