from __future__ import annotations

from perf_benchmark.core.lifecycle import SELECTOR_BATCH_COMPLETED
from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.async_duckdb import AsyncDuckDB
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.pipeline.streaming import CANONICAL_SCHEMA, streaming_settings


class TokenLengthSelector:
    def select(self, source, run: Run, ctx: StageContext):
        required = ("input_tokens_gt", "output_tokens_lt", "limit")
        missing = [name for name in required if name not in ctx.settings]
        if missing:
            raise ValueError(f"missing selector settings: {', '.join(missing)}")
        input_gt = int(ctx.settings["input_tokens_gt"])
        output_lt = int(ctx.settings["output_tokens_lt"])
        limit = int(ctx.settings["limit"])
        if input_gt < 0 or output_lt <= 0 or limit <= 0:
            raise ValueError("selector thresholds and limit are invalid")

        async def generate():
            database = AsyncDuckDB(ctx.run.config, "benchmark-selector")
            await database.open()
            await database.execute(_CREATE)
            try:
                async for batch in source:
                    if not batch.schema.equals(CANONICAL_SCHEMA):
                        raise TypeError("normalization output does not match canonical schema")
                    await database.insert("canonical", batch)
                candidates = int(await database.scalar(
                    "SELECT count(DISTINCT session_id) FROM canonical"
                ))
                if candidates == 0:
                    raise ValueError("selector received no normalized records")
                parameters = [input_gt, output_lt]
                qualified = int(await database.scalar(_QUALIFIED, parameters))
                if qualified < limit:
                    raise ValueError(
                        f"only {qualified} of {candidates} candidates satisfy "
                        f"every Turn input_tokens>{input_gt} and "
                        f"output_tokens<{output_lt}; required {limit}"
                    )
                batch_rows, _, _ = streaming_settings(ctx.run.config)
                await database.query(_SELECTED, [*parameters, limit], batch_rows)
                selected_rows = 0
                batch_index = 0
                while True:
                    batch = await database.next_batch()
                    if batch is None:
                        break
                    output = batch.cast(CANONICAL_SCHEMA)
                    selected_rows += output.num_rows
                    await ctx.run.events.emit(
                        SELECTOR_BATCH_COMPLETED,
                        stage="selector",
                        data={"batch_index": batch_index, "rows": output.num_rows},
                    )
                    batch_index += 1
                    yield output
                run.counts.update({
                    "candidates": candidates,
                    "qualified": qualified,
                    "selected": limit,
                    "selected_turns": selected_rows,
                })
            finally:
                await database.close()

        return generate()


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
_QUALIFIED = """
SELECT count(*) FROM (
  SELECT session_id FROM canonical GROUP BY session_id
  HAVING bool_and(estimated_input_tokens > ?)
     AND bool_and(reference_output_tokens < ?)
)
"""
_SELECTED = """
WITH eligible AS (
  SELECT session_id, min(source_order) AS session_order
  FROM canonical GROUP BY session_id
  HAVING bool_and(estimated_input_tokens > ?)
     AND bool_and(reference_output_tokens < ?)
), chosen AS (
  SELECT * FROM eligible ORDER BY session_order, session_id LIMIT ?
)
SELECT canonical.* FROM canonical JOIN chosen USING (session_id)
ORDER BY chosen.session_order, canonical.turn_ordinal, canonical.source_order
"""


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "token-length", "selector", TokenLengthSelector,
        "Select complete Sessions whose every Turn meets token limits",
    ))


__all__ = ["TokenLengthSelector", "register"]
