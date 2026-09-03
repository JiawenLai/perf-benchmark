from __future__ import annotations

from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.selector._arrow import (
    metadata_query,
    MetadataSelector,
    selected_batches,
)


@register_plugin(
    stage="selector",
    name="token-length",
    description="Select complete Sessions whose every Turn meets token limits",
)
class TokenLengthSelector(MetadataSelector):
    def select_metadata(self, table, ctx):
        required = ("input_tokens_gt", "output_tokens_lt", "limit")
        missing = [name for name in required if name not in ctx.settings]
        if missing:
            raise ValueError(f"missing selector settings: {', '.join(missing)}")
        input_gt = int(ctx.settings["input_tokens_gt"])
        output_lt = int(ctx.settings["output_tokens_lt"])
        limit = int(ctx.settings["limit"])
        if input_gt < 0 or output_lt <= 0 or limit <= 0:
            raise ValueError("selector thresholds and limit are invalid")

        with metadata_query(table) as db:
            db.execute(
                """
                CREATE TEMP TABLE sessions AS
                SELECT session_id, min(source_order) AS first_order,
                       min(input_ordinal) AS first_seen,
                       bool_and(estimated_input_tokens > ?)
                       AND count(reference_output_tokens) > 0
                       AND max(reference_output_tokens) < ? AS qualified
                FROM metadata GROUP BY session_id
            """,
                [input_gt, output_lt],
            )
            candidates, qualified = db.execute(
                "SELECT count(*), count(*) FILTER (WHERE qualified) FROM sessions"
            ).fetchone()
            if qualified < limit:
                raise ValueError(
                    f"only {qualified} of {candidates} candidates satisfy "
                    f"every Turn input_tokens>{input_gt} and "
                    f"output_tokens<{output_lt}; required {limit}"
                )
            batches, turns = selected_batches(
                db,
                """
                SELECT metadata.* FROM metadata JOIN (
                  SELECT session_id, first_order, first_seen FROM sessions
                  WHERE qualified ORDER BY first_order, first_seen LIMIT ?
                ) chosen USING(session_id)
                ORDER BY first_order, first_seen, turn_order_key
            """,
                [limit],
            )
            return batches, {
                "candidates": candidates,
                "qualified": qualified,
                "selected": limit,
                "selected_turns": turns,
            }


__all__ = ["TokenLengthSelector"]
