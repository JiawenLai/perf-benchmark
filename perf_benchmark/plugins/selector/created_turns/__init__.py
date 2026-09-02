from __future__ import annotations

from collections import defaultdict

import pyarrow as pa

from perf_benchmark.core.lifecycle import SELECTOR_BATCH_COMPLETED
from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.pipeline.streaming import NORMALIZED_SCHEMA, SELECTED_SCHEMA


class CreatedTurnsSelector:
    def select(self, source, run: Run, ctx):
        limit = int(ctx.settings.get("limit", 0))
        if limit <= 0:
            raise ValueError("created-turns limit must be positive")

        async def generate():
            rows: list[dict[str, object]] = []
            async for batch in source:
                if not batch.schema.equals(NORMALIZED_SCHEMA):
                    raise TypeError("normalization output does not match normalized schema")
                rows.extend(batch.to_pylist())
            if len(rows) < limit:
                raise ValueError(
                    f"only {len(rows)} Turns are available; required {limit}"
                )
            by_session: dict[str, list[dict[str, object]]] = defaultdict(list)
            seen_keys: set[tuple[str, int]] = set()
            for row in rows:
                if row["created_at"] is None:
                    raise ValueError("created-turns requires created_at")
                session = str(row["session_id"])
                key = int(row["turn_order_key"])
                identity = (session, key)
                if identity in seen_keys:
                    raise ValueError(
                        f"session has ambiguous turn_order_key: {session}"
                    )
                seen_keys.add(identity)
                by_session[session].append(row)

            ranked = sorted(
                rows,
                key=lambda row: (row["created_at"], int(row["source_order"])),
            )
            chosen = ranked[:limit]
            chosen_by_session: dict[str, list[dict[str, object]]] = defaultdict(list)
            first_rank: dict[str, int] = {}
            for rank, row in enumerate(chosen):
                session = str(row["session_id"])
                first_rank.setdefault(session, rank)
                chosen_by_session[session].append(row)

            ordered_sessions = sorted(first_rank, key=first_rank.__getitem__)
            selected: list[dict[str, object]] = []
            for session_ordinal, session in enumerate(ordered_sessions):
                all_turns = sorted(
                    by_session[session], key=lambda row: int(row["turn_order_key"])
                )
                turns = sorted(
                    chosen_by_session[session],
                    key=lambda row: int(row["turn_order_key"]),
                )
                if [row["turn_id"] for row in turns] != [
                    row["turn_id"] for row in all_turns[:len(turns)]
                ]:
                    raise ValueError(
                        f"selected Turns are not a Session prefix: {session}"
                    )
                for turn_ordinal, row in enumerate(turns):
                    selected.append({
                        **row,
                        "session_ordinal": session_ordinal,
                        "turn_ordinal": turn_ordinal,
                    })

            output = pa.RecordBatch.from_pylist(selected, schema=SELECTED_SCHEMA)
            run.counts.update({
                "candidates": len(by_session),
                "selected": len(ordered_sessions),
                "selected_turns": len(selected),
            })
            await ctx.run.events.emit(
                SELECTOR_BATCH_COMPLETED,
                stage="selector",
                data={"batch_index": 0, "rows": output.num_rows},
            )
            yield output

        return generate()


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "created-turns",
        "selector",
        CreatedTurnsSelector,
        "Select the earliest complete Session prefixes by Turn creation time",
    ))


__all__ = ["CreatedTurnsSelector", "register"]
