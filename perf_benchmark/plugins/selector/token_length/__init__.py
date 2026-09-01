from __future__ import annotations

import pyarrow as pa

from perf_benchmark.core.lifecycle import SELECTOR_BATCH_COMPLETED
from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.pipeline.streaming import CANONICAL_SCHEMA, streaming_settings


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
            batch_rows, _, _ = streaming_settings(ctx.run.config)
            current_session = None
            current_rows = []
            completed = set()
            output_rows = []
            candidates = 0
            qualified = 0
            selected = 0
            selected_rows = 0
            batch_index = 0

            async def emit(complete):
                nonlocal batch_index
                while len(output_rows) >= batch_rows or (complete and output_rows):
                    size = min(batch_rows, len(output_rows))
                    rows = output_rows[:size]
                    del output_rows[:size]
                    output = pa.RecordBatch.from_pylist(
                        rows,
                        schema=CANONICAL_SCHEMA,
                    )
                    await ctx.run.events.emit(
                        SELECTOR_BATCH_COMPLETED,
                        stage="selector",
                        data={"batch_index": batch_index, "rows": output.num_rows},
                    )
                    batch_index += 1
                    yield output

            def select_session(rows):
                nonlocal candidates, qualified, selected, selected_rows
                candidates += 1
                outputs = [
                    row["reference_output_tokens"]
                    for row in rows
                    if row["reference_output_tokens"] is not None
                ]
                keep = (
                    all(row["estimated_input_tokens"] > input_gt for row in rows)
                    and bool(outputs)
                    and all(value < output_lt for value in outputs)
                )
                if keep:
                    qualified += 1
                    selected += 1
                    selected_rows += len(rows)
                    output_rows.extend(rows)

            try:
                async for batch in source:
                    if not batch.schema.equals(CANONICAL_SCHEMA):
                        raise TypeError("normalization output does not match canonical schema")
                    for row in batch.to_pylist():
                        session = str(row["session_id"])
                        if current_session is None:
                            current_session = session
                        elif session != current_session:
                            completed.add(current_session)
                            if session in completed:
                                raise ValueError(f"session_id is not contiguous: {session}")
                            select_session(current_rows)
                            current_rows = []
                            current_session = session
                            async for output in emit(False):
                                yield output
                            if selected == limit:
                                async for output in emit(True):
                                    yield output
                                run.counts.update({
                                    "candidates": candidates,
                                    "qualified": qualified,
                                    "selected": selected,
                                    "selected_turns": selected_rows,
                                })
                                return
                        if current_rows and row["turn_ordinal"] <= current_rows[-1]["turn_ordinal"]:
                            raise ValueError(
                                "turn ordinal is not strictly increasing in session "
                                f"{session}"
                            )
                        current_rows.append(row)
                if current_rows:
                    select_session(current_rows)
                    async for output in emit(False):
                        yield output
                if selected < limit:
                    raise ValueError(
                        f"only {qualified} of {candidates} candidates satisfy "
                        f"every Turn input_tokens>{input_gt} and "
                        f"output_tokens<{output_lt}; required {limit}"
                    )
                async for output in emit(True):
                    yield output
                run.counts.update({
                    "candidates": candidates,
                    "qualified": qualified,
                    "selected": selected,
                    "selected_turns": selected_rows,
                })
            finally:
                close = getattr(source, "aclose", None)
                if close is not None:
                    await close()

        return generate()


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "token-length", "selector", TokenLengthSelector,
        "Select complete Sessions whose every Turn meets token limits",
    ))


__all__ = ["TokenLengthSelector", "register"]
