from __future__ import annotations

from collections import defaultdict

import pyarrow as pa

from perf_benchmark.core.lifecycle import SELECTOR_BATCH_COMPLETED
from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.pipeline.streaming import NORMALIZED_SCHEMA, SELECTED_SCHEMA


class TokenLengthSelector:
    def select(self, source, run: Run, ctx):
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
            sessions: dict[str, list[dict[str, object]]] = defaultdict(list)
            first_order: dict[str, int] = {}
            seen_keys: set[tuple[str, int]] = set()
            async for batch in source:
                if not batch.schema.equals(NORMALIZED_SCHEMA):
                    raise TypeError("normalization output does not match normalized schema")
                for row in batch.to_pylist():
                    session = str(row["session_id"])
                    key = int(row["turn_order_key"])
                    identity = (session, key)
                    if identity in seen_keys:
                        raise ValueError(
                            f"session has ambiguous turn_order_key: {session}"
                        )
                    seen_keys.add(identity)
                    sessions[session].append(row)
                    first_order[session] = min(
                        first_order.get(session, int(row["source_order"])),
                        int(row["source_order"]),
                    )

            qualified: list[str] = []
            for session in sorted(sessions, key=first_order.__getitem__):
                turns = sessions[session]
                outputs = [
                    int(row["reference_output_tokens"])
                    for row in turns
                    if row["reference_output_tokens"] is not None
                ]
                if (
                    all(int(row["estimated_input_tokens"]) > input_gt for row in turns)
                    and outputs
                    and all(value < output_lt for value in outputs)
                ):
                    qualified.append(session)
            if len(qualified) < limit:
                raise ValueError(
                    f"only {len(qualified)} of {len(sessions)} candidates satisfy "
                    f"every Turn input_tokens>{input_gt} and "
                    f"output_tokens<{output_lt}; required {limit}"
                )

            selected: list[dict[str, object]] = []
            for session_ordinal, session in enumerate(qualified[:limit]):
                turns = sorted(
                    sessions[session], key=lambda row: int(row["turn_order_key"])
                )
                for turn_ordinal, row in enumerate(turns):
                    selected.append({
                        **row,
                        "session_ordinal": session_ordinal,
                        "turn_ordinal": turn_ordinal,
                    })
            output = pa.RecordBatch.from_pylist(selected, schema=SELECTED_SCHEMA)
            run.counts.update({
                "candidates": len(sessions),
                "qualified": len(qualified),
                "selected": limit,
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
        "token-length",
        "selector",
        TokenLengthSelector,
        "Select complete Sessions whose every Turn meets token limits",
    ))


__all__ = ["TokenLengthSelector", "register"]
