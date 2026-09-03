from __future__ import annotations

from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.selector._arrow import (
    metadata_query,
    MetadataSelector,
    selected_batches,
)


@register_plugin(
    stage="selector",
    name="created-turns",
    description="Select the earliest complete Session prefixes by Turn creation time",
)
class CreatedTurnsSelector(MetadataSelector):
    def select_metadata(self, table, ctx):
        limit = int(ctx.settings.get("limit", 0))
        if limit <= 0:
            raise ValueError("created-turns limit must be positive")

        if table.num_rows < limit:
            raise ValueError(f"only {table.num_rows} Turns are available; required {limit}")
        with metadata_query(table) as db:
            if table.column("created_at").null_count:
                raise ValueError("created-turns requires created_at")
            candidates = db.execute("SELECT count(DISTINCT session_id) FROM metadata").fetchone()[0]
            db.execute(
                """
                CREATE TEMP TABLE chosen AS
                SELECT *, row_number() OVER (
                    PARTITION BY session_id ORDER BY turn_order_key
                ) - 1 AS turn_ordinal,
                row_number() OVER (
                    ORDER BY created_at, source_order, input_ordinal
                ) AS selection_rank
                FROM metadata ORDER BY selection_rank LIMIT ?
            """,
                [limit],
            )
            invalid = db.execute("""
                SELECT session_id FROM chosen GROUP BY session_id
                HAVING max(turn_ordinal) != count(*) - 1 LIMIT 1
            """).fetchone()
            if invalid:
                raise ValueError(f"selected Turns are not a Session prefix: {invalid[0]}")
            selected = db.execute("SELECT count(DISTINCT session_id) FROM chosen").fetchone()[0]
            batches, turns = selected_batches(
                db,
                """
                SELECT chosen.* EXCLUDE (turn_ordinal) FROM chosen
                ORDER BY min(selection_rank) OVER (PARTITION BY session_id), turn_order_key
            """,
            )
            return batches, {
                "candidates": candidates,
                "selected": selected,
                "selected_turns": turns,
            }


__all__ = ["CreatedTurnsSelector"]
