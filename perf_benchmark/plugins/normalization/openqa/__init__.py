from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pyarrow as pa
from tokenizers import Tokenizer

from perf_benchmark.core.lifecycle import NORMALIZATION_BATCH_COMPLETED, NORMALIZATION_RECORD_FAILED
from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.pipeline.payloads import CHUNK_BYTES
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.pipeline.streaming import CANONICAL_SCHEMA

PAYLOAD_KIND = "chat.messages-json-seq.v1"


class OpenQANormalization:
    def transform(self, source, run: Run, ctx: StageContext):
        path_value = ctx.settings.get("tokenizer_path")
        if not path_value:
            raise ValueError("normalization tokenizer_path is required")
        path = Path(str(path_value)).expanduser()
        if not path.is_absolute():
            path = ctx.base_dir / path
        if not path.is_file():
            raise ValueError("tokenizer.json does not exist")
        tokenizer = Tokenizer.from_file(str(path))

        async def generate():
            async for batch in source.batches():
                required = {SOURCE_ORDER_COLUMN, "question", "chatgpt_answers"}
                missing = required - set(batch.schema.names)
                if missing:
                    raise TypeError(
                        "loader output is missing OpenQA fields: "
                        + ", ".join(sorted(missing))
                    )
                rows = []
                for index in range(batch.num_rows):
                    try:
                        record = {
                            name: batch.column(batch.schema.get_field_index(name))[index].as_py()
                            for name in batch.schema.names
                            if name != SOURCE_ORDER_COLUMN
                        }
                        question = record.get("question")
                        answers = record.get("chatgpt_answers")
                        if isinstance(answers, str):
                            answers = json.loads(answers)
                        if not isinstance(question, str) or not question.strip():
                            raise TypeError("question must be non-empty text")
                        if not isinstance(answers, list) or not answers or not isinstance(answers[0], str):
                            raise TypeError("chatgpt_answers[0] must be text")
                        source_order = int(batch.column(
                            batch.schema.get_field_index(SOURCE_ORDER_COLUMN)
                        )[index].as_py())
                        source_session_id = str(
                            record.get("session_id") or record.get("id")
                            or f"openqa-{source_order + 1}"
                        )
                        source_turn_id = str(
                            record.get("turn_id") or f"{source_session_id}:turn-1"
                        )
                        reference = answers[0]
                        created = record.get("created_at")
                        if isinstance(created, str):
                            created = datetime.fromisoformat(created.replace("Z", "+00:00"))
                        elif not isinstance(created, datetime):
                            created = None
                        payload_ref = await ctx.run.payloads.append(
                            _message_chunks(question),
                            kind=PAYLOAD_KIND,
                        )
                        rows.append({
                            "source_order": source_order,
                            "session_id": f"{run.id}:{source_session_id}",
                            "turn_id": f"{run.id}:{source_turn_id}",
                            "turn_ordinal": int(record.get("turn_ordinal", 0)),
                            "request_payload_ref": payload_ref.value,
                            "request_payload_kind": payload_ref.kind,
                            "request_payload_bytes": payload_ref.byte_length,
                            "estimated_input_tokens": len(
                                tokenizer.encode(question, add_special_tokens=False).ids
                            ),
                            "reference_output_tokens": len(
                                tokenizer.encode(reference, add_special_tokens=False).ids
                            ),
                            "created_at": created,
                            "metadata_json": json.dumps({
                                "source_order": source_order,
                                "source_session_id": source_session_id,
                                "source_turn_id": source_turn_id,
                            }, ensure_ascii=False),
                        })
                    except Exception as exc:
                        await ctx.run.events.emit(
                            NORMALIZATION_RECORD_FAILED,
                            stage="normalization",
                            data={
                                "row_index": index,
                                "error": f"{type(exc).__name__}: {exc}",
                            },
                        )
                        raise
                output = pa.RecordBatch.from_pylist(rows, schema=CANONICAL_SCHEMA)
                await ctx.run.events.emit(
                    NORMALIZATION_BATCH_COMPLETED,
                    stage="normalization",
                    data={"rows": output.num_rows, "metadata_bytes": output.nbytes},
                )
                yield output

        return generate()


async def _message_chunks(question: str):
    yield b'{"role":"user","content":"'
    for start in range(0, len(question), CHUNK_BYTES // 4):
        escaped = json.dumps(
            question[start:start + CHUNK_BYTES // 4],
            ensure_ascii=False,
        )[1:-1].encode("utf-8")
        for offset in range(0, len(escaped), CHUNK_BYTES):
            yield escaped[offset:offset + CHUNK_BYTES]
    yield b'"}'


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "openqa", "normalization", OpenQANormalization, "4",
        "Normalize one raw Arrow row at a time to canonical payload metadata",
    ))


__all__ = ["OpenQANormalization", "PAYLOAD_KIND", "register"]
