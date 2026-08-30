from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pyarrow as pa
from tokenizers import Tokenizer

from perf_benchmark.core.lifecycle import NORMALIZATION_BATCH_COMPLETED, NORMALIZATION_RECORD_FAILED
from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.pipeline.streaming import CANONICAL_SCHEMA


class OpenQANormalization:
    def transform(self, source, run: Run, ctx: StageContext):
        path_value = ctx.settings.get("tokenizer_path")
        if not path_value:
            raise ValueError("normalization tokenizer_path is required")
        path = Path(str(path_value)).expanduser()
        if not path.is_absolute():
            path = ctx.base_dir / path
        if not path.is_file():
            raise ValueError(f"tokenizer.json does not exist: {path}")
        tokenizer = Tokenizer.from_file(str(path))

        async def generate():
            async for batch in source:
                rows = []
                for index, record in enumerate(batch.to_pylist()):
                    try:
                        question = record.get("question")
                        answers = record.get("chatgpt_answers")
                        if not isinstance(question, str) or not question.strip():
                            raise TypeError("question must be non-empty text")
                        if not isinstance(answers, list) or not answers or not isinstance(answers[0], str):
                            raise TypeError("chatgpt_answers[0] must be text")
                        source_order = int(record["source_order"])
                        source_session_id = str(
                            record.get("session_id") or record.get("id")
                            or f"openqa-{source_order + 1}"
                        )
                        source_turn_id = str(
                            record.get("turn_id") or f"{source_session_id}:turn-1"
                        )
                        session_id = f"{run.id}:{source_session_id}"
                        turn_id = f"{run.id}:{source_turn_id}"
                        reference = answers[0]
                        created = record.get("created_at")
                        if isinstance(created, str):
                            created = datetime.fromisoformat(created.replace("Z", "+00:00"))
                        elif not isinstance(created, datetime):
                            created = None
                        rows.append({
                            "source_order": source_order, "session_id": session_id,
                            "turn_id": turn_id, "turn_ordinal": int(record.get("turn_ordinal", 0)),
                            "messages_json": json.dumps(
                                [{"role": "user", "content": question}], ensure_ascii=False
                            ),
                            "reference_output": reference,
                            "estimated_input_tokens": len(
                                tokenizer.encode(question, add_special_tokens=False).ids
                            ),
                            "reference_output_tokens": len(
                                tokenizer.encode(reference, add_special_tokens=False).ids
                            ),
                            "created_at": created,
                            "metadata_json": json.dumps({
                                "human_answers": record.get("human_answers", []),
                                "source_order": source_order,
                                "source_session_id": source_session_id,
                                "source_turn_id": source_turn_id,
                            }, ensure_ascii=False),
                        })
                    except Exception as exc:
                        await ctx.run.events.emit(
                            NORMALIZATION_RECORD_FAILED, stage="normalization",
                            data={"row_index": index, "error": f"{type(exc).__name__}: {exc}"},
                        )
                        raise
                output = pa.RecordBatch.from_pylist(rows, schema=CANONICAL_SCHEMA)
                await ctx.run.events.emit(
                    NORMALIZATION_BATCH_COMPLETED, stage="normalization",
                    data={"rows": output.num_rows, "bytes": output.nbytes},
                )
                yield output
        return generate()


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "openqa", "normalization", OpenQANormalization, "2",
        "Normalize OpenQA Arrow batches to the canonical Turn schema",
    ))


__all__ = ["OpenQANormalization", "register"]
