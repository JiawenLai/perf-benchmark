from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.selector._arrow import (
    metadata_query,
    MetadataSelector,
    selected_batches,
)


@register_plugin(
    stage="selector",
    name="all",
    description="Keep every complete Session",
)
class AllSelector(MetadataSelector):
    def select_metadata(self, table, ctx):
        with metadata_query(table) as db:
            batches, turns = selected_batches(
                db,
                """
                SELECT * FROM metadata ORDER BY
                  min(source_order) OVER (PARTITION BY session_id),
                  min(input_ordinal) OVER (PARTITION BY session_id), turn_order_key
            """,
            )
            count = len(set(table.column("session_id").to_pylist()))
            return batches, {"candidates": count, "selected": count, "selected_turns": turns}
