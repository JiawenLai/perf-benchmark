import pyarrow as pa
import pytest
from types import SimpleNamespace
from typing import Any, cast

from perf_benchmark.core.models import Trial
from perf_benchmark.pipeline.payloads import PayloadRef
from perf_benchmark.pipeline.streaming import (
    CANONICAL_SCHEMA,
    StreamingInput,
    decode_sessions,
)


def _row(session_id, turn_id, ordinal):
    return {
        "source_order": ordinal,
        "session_id": session_id,
        "turn_id": turn_id,
        "turn_ordinal": ordinal,
        "request_payload_ref": f"request:{ordinal}:1",
        "request_payload_kind": "chat.messages-json-seq.v1",
        "request_payload_bytes": 1,
        "estimated_input_tokens": 1,
        "reference_output_tokens": 1,
        "created_at": None,
        "metadata_json": "{}",
    }


async def _batches(rows):
    yield pa.RecordBatch.from_pylist(
        rows,
        schema=CANONICAL_SCHEMA,
    )


async def test_session_decoder_preserves_ordinals_and_namespaces_ids() -> None:
    trial = Trial(id="trial")
    sessions = [
        item async for item in decode_sessions(
            _batches([
                _row("source-session", "turn-2", 2),
                _row("source-session", "turn-4", 4),
            ]),
            trial,
        )
    ]
    assert [turn.ordinal for turn in sessions[0].turns] == [2, 4]
    assert sessions[0].id == "trial:session-0"
    assert sessions[0].turns[0].id == "trial:turn-0-2"
    assert (
        sessions[0].turns[0].metadata["source_turn_id"]
        == "turn-2"
    )
    assert sessions[0].turns[0].request_payload_ref == PayloadRef(
        "request:2:1",
        "chat.messages-json-seq.v1",
        1,
    )
    assert not hasattr(sessions[0].turns[0], "request_messages")


async def test_session_decoder_rejects_non_increasing_turns() -> None:
    with pytest.raises(ValueError, match="strictly increasing"):
        _ = [
            item async for item in decode_sessions(
                _batches([
                    _row("session", "turn-2", 2),
                    _row("session", "turn-1", 1),
                ]),
                Trial(id="trial"),
            )
        ]


def test_streaming_input_rejects_unsupported_payload_kind() -> None:
    streaming = StreamingInput(cast(
        Any,
        SimpleNamespace(payload_kinds={"unsupported.payload.v1"}),
    ))
    with pytest.raises(ValueError, match="unsupported.payload.v1"):
        streaming.validate_payload_kinds(
            frozenset({"chat.messages-json-seq.v1"})
        )
