from __future__ import annotations

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.selector._arrow import metadata_query, select_batches, selected_batches


class CreatedTurnsSelector:
    def select(self, source, run: Run, ctx):
        limit = int(ctx.settings.get("limit", 0))
        if limit <= 0:
            raise ValueError("created-turns limit must be positive")

        def select(table):
            if table.num_rows < limit:
                raise ValueError(f"only {table.num_rows} Turns are available; required {limit}")
            with metadata_query(table) as db:
                if table.column("created_at").null_count:
                    raise ValueError("created-turns requires created_at")
                candidates = db.execute(
                    "SELECT count(DISTINCT session_id) FROM metadata"
                ).fetchone()[0]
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
                db.execute("""
                    SELECT chosen.*, sessions.session_ordinal
                    FROM chosen JOIN (
                        SELECT session_id, row_number() OVER (
                            ORDER BY min(selection_rank)
                        ) - 1 AS session_ordinal
                        FROM chosen GROUP BY session_id
                    ) sessions USING (session_id)
                    ORDER BY session_ordinal, turn_ordinal
                """)
                batches, turns = selected_batches(db)
                return batches, {
                    "candidates": candidates,
                    "selected": selected,
                    "selected_turns": turns,
                }

        return select_batches(source, run, ctx, select)


def register(registry: StageRegistry) -> None:
    registry.register(
        PluginSpec(
            "created-turns",
            "selector",
            CreatedTurnsSelector,
            "Select the earliest complete Session prefixes by Turn creation time",
        )
    )


__all__ = ["CreatedTurnsSelector", "register"]
