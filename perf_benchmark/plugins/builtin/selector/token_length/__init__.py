from __future__ import annotations

import asyncio

import pyarrow as pa

from perf_benchmark.core.lifecycle import SELECTOR_BATCH_COMPLETED
from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.pipeline.streaming import CANONICAL_SCHEMA, duckdb_connection, streaming_settings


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
            connection = duckdb_connection(ctx.run.config)
            try:
                initialized = False
                candidates = 0
                async for batch in source:
                    if not batch.schema.equals(CANONICAL_SCHEMA):
                        raise TypeError("normalization output does not match canonical schema")
                    candidates += batch.num_rows
                    connection.register("_batch", pa.Table.from_batches([batch]))
                    if not initialized:
                        connection.execute("CREATE TEMP TABLE canonical AS SELECT * FROM _batch LIMIT 0")
                        initialized = True
                    connection.execute("INSERT INTO canonical SELECT * FROM _batch")
                    connection.unregister("_batch")
                if not initialized:
                    raise ValueError("selector received no normalized records")
                qualified_row = connection.execute(
                    "SELECT count(DISTINCT session_id) FROM canonical "
                    "WHERE estimated_input_tokens > ? AND reference_output_tokens < ?",
                    [input_gt, output_lt],
                ).fetchone()
                if qualified_row is None:
                    raise RuntimeError("selector count query returned no row")
                qualified = int(qualified_row[0])
                if qualified < limit:
                    raise ValueError(
                        f"only {qualified} of {candidates} candidates satisfy "
                        f"input_tokens>{input_gt} and output_tokens<{output_lt}; required {limit}"
                    )
                query = """
                    WITH qualified AS (
                      SELECT * FROM canonical
                      WHERE estimated_input_tokens > ? AND reference_output_tokens < ?
                    ), chosen AS (
                      SELECT session_id, min(source_order) AS session_order
                      FROM qualified GROUP BY session_id
                      ORDER BY session_order LIMIT ?
                    )
                    SELECT q.* FROM qualified q JOIN chosen c USING (session_id)
                    ORDER BY c.session_order, q.turn_ordinal
                """
                batch_rows, _, _ = streaming_settings(ctx.run.config)
                reader = connection.execute(
                    query, [input_gt, output_lt, limit]
                ).to_arrow_reader(batch_rows)
                selected_rows = 0
                for index, batch in enumerate(reader):
                    batch = batch.cast(CANONICAL_SCHEMA)
                    selected_rows += batch.num_rows
                    await ctx.run.events.emit(
                        SELECTOR_BATCH_COMPLETED, stage="selector",
                        data={"batch_index": index, "rows": batch.num_rows},
                    )
                    yield batch
                    await asyncio.sleep(0)
                run.counts.update({
                    "candidates": candidates, "qualified": qualified, "selected": limit,
                })
            finally:
                connection.close()
        return generate()


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "token-length", "selector", TokenLengthSelector, "2",
        "Filter and order canonical Arrow data with DuckDB",
    ))


__all__ = ["TokenLengthSelector", "register"]
