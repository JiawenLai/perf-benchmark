from __future__ import annotations

import asyncio
from contextlib import contextmanager
from abc import abstractmethod

import duckdb
import pyarrow as pa

from perf_benchmark.core.lifecycle import SELECTOR_BATCH_COMPLETED
from perf_benchmark.pipeline.contracts.stages import SelectorPlugin
from perf_benchmark.pipeline.streaming import NORMALIZED_SCHEMA, SELECTED_SCHEMA


class MetadataSelector(SelectorPlugin):
    @abstractmethod
    def select_metadata(self, table, ctx): ...

    async def select(self, source, run, ctx):
        batches = []
        async for batch in source:
            if not batch.schema.equals(NORMALIZED_SCHEMA):
                raise TypeError("normalization output does not match normalized schema")
            batches.append(batch)
        output, counts = await asyncio.to_thread(
            self.select_metadata,
            pa.Table.from_batches(batches, schema=NORMALIZED_SCHEMA),
            ctx,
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


def selected_batches(db, query, parameters=()):
    db.execute(
        f"""
        WITH ordered AS (
          SELECT *, row_number() OVER () AS selected_order FROM ({query})
        ), sessions AS (
          SELECT session_id, row_number() OVER (ORDER BY min(selected_order))-1
            AS session_ordinal FROM ordered GROUP BY session_id
        )
        SELECT ordered.*, sessions.session_ordinal,
          row_number() OVER (PARTITION BY session_id ORDER BY selected_order)-1 AS turn_ordinal
        FROM ordered JOIN sessions USING(session_id)
        ORDER BY session_ordinal, turn_ordinal
    """,
        parameters,
    )
    table = db.to_arrow_table().select(SELECTED_SCHEMA.names).cast(SELECTED_SCHEMA)
    return table.to_batches(max_chunksize=65_536), table.num_rows
