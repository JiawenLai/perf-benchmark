from __future__ import annotations

import asyncio
from contextlib import contextmanager

import duckdb
import pyarrow as pa

from perf_benchmark.core.lifecycle import SELECTOR_BATCH_COMPLETED
from perf_benchmark.pipeline.streaming import NORMALIZED_SCHEMA, SELECTED_SCHEMA


async def select_batches(source, run, ctx, select):
    batches = []
    async for batch in source:
        if not batch.schema.equals(NORMALIZED_SCHEMA):
            raise TypeError("normalization output does not match normalized schema")
        batches.append(batch)
    output, counts = await asyncio.to_thread(
        select,
        pa.Table.from_batches(batches, schema=NORMALIZED_SCHEMA),
    )
    batches.clear()
    run.counts.update(counts)
    for index, batch in enumerate(output):
        await ctx.events.emit(
            SELECTOR_BATCH_COMPLETED,
            stage="selector",
            data={"batch_index": index, "rows": batch.num_rows},
        )
        yield batch


@contextmanager
def metadata_query(table):
    with duckdb.connect(config={"threads": 1}) as db:
        db.register("raw_metadata", table)
        db.execute("""
            CREATE VIEW metadata AS
            SELECT *, row_number() OVER () AS input_ordinal FROM raw_metadata
        """)
        duplicate = db.execute("""
            SELECT session_id FROM metadata GROUP BY session_id, turn_order_key
            HAVING count(*) > 1 LIMIT 1
        """).fetchone()
        if duplicate:
            raise ValueError(f"session has ambiguous turn_order_key: {duplicate[0]}")
        yield db


def selected_batches(db):
    table = db.to_arrow_table().select(SELECTED_SCHEMA.names).cast(SELECTED_SCHEMA)
    return table.to_batches(max_chunksize=65_536), table.num_rows
