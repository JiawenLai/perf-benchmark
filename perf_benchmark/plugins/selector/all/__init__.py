from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.selector._arrow import metadata_query, select_batches, selected_batches


@register_plugin(
    stage="selector",
    name="all",
    description="Keep every complete Session",
)
class AllSelector:
    def select(self, source, run, ctx):
        def select(table):
            with metadata_query(table) as db:
                db.execute("""
                    SELECT metadata.*, sessions.session_ordinal,
                      row_number() OVER (PARTITION BY session_id ORDER BY turn_order_key)-1
                        AS turn_ordinal
                    FROM metadata JOIN (
                      SELECT session_id, row_number() OVER (
                        ORDER BY min(source_order), min(input_ordinal))-1 AS session_ordinal
                      FROM metadata GROUP BY session_id
                    ) sessions USING(session_id)
                    ORDER BY session_ordinal,turn_ordinal
                """)
                batches, turns = selected_batches(db)
                count = len(set(table.column("session_id").to_pylist()))
                return batches, {"candidates": count, "selected": count, "selected_turns": turns}
        return select_batches(source, run, ctx, select)
