import json

import pyarrow as pa
import pytest

from perf_benchmark.pipeline.streaming import (
    CANONICAL_SCHEMA,
    decode_sessions,
)


def _row(session_id, turn_id, ordinal):
    return {
        "source_order": ordinal,
        "session_id": session_id,
        "turn_id": turn_id,
        "turn_ordinal": ordinal,
        "messages_json": json.dumps([
            {"role": "user", "content": "q"}
        ]),
        "reference_output": "a",
        "estimated_input_tokens": 1,
        "reference_output_tokens": 1,
        "created_at": None,
        "metadata_json": "{}",
    }


async def _batches(rows):
    yield pa.RecordBatch.from_pylist(rows, schema=CANONICAL_SCHEMA)


async def test_session_decoder_preserves_canonical_turn_ordinals() -> None:
    sessions = [
        item async for item in decode_sessions(
            _batches([
                _row("session", "turn-2", 2),
                _row("session", "turn-4", 4),
            ]),
            "trial",
        )
    ]
    assert [turn.ordinal for turn in sessions[0].turns] == [2, 4]


async def test_session_decoder_rejects_non_increasing_turns() -> None:
    with pytest.raises(ValueError, match="strictly increasing"):
        _ = [
            item async for item in decode_sessions(
                _batches([
                    _row("session", "turn-2", 2),
                    _row("session", "turn-1", 1),
                ]),
                "trial",
            )
        ]
