import pyarrow as pa
import pytest

from perf_benchmark.core.models import Trial
from perf_benchmark.pipeline.payloads import PayloadRef
from perf_benchmark.pipeline.streaming import (
    CANONICAL_SCHEMA,
    decode_sessions,
)
from perf_benchmark.pipeline.replay import ReplayStore


def _row(session_id, turn_id, ordinal, metadata="{}"):
    return {
        "source_order": ordinal,
        "session_id": session_id,
        "turn_id": turn_id,
        "turn_ordinal": ordinal,
        "input_kind": "chat",
        "context_mode": "snapshot",
        "request_payload_ref": f"request:{ordinal}:1",
        "request_payload_bytes": 1,
        "recorded_response_payload_ref": None,
        "recorded_response_payload_bytes": None,
        "estimated_input_tokens": 1,
        "reference_output_tokens": 1,
        "created_at": None,
        "metadata_json": metadata,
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
        1,
    )
    assert not hasattr(sessions[0].turns[0], "request_messages")


async def test_session_decoder_preserves_source_session_metadata() -> None:
    sessions = [
        item async for item in decode_sessions(
            _batches([_row(
                "run:request-id",
                "run:turn-id",
                0,
                '{"source_session_id":"source-token"}',
            )]),
            Trial(id="trial"),
        )
    ]
    assert sessions[0].metadata["source_session_id"] == "source-token"
    assert sessions[0].turns[0].metadata["source_session_id"] == "source-token"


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


async def test_arrow_replay_store_replays_and_removes_temporary_files(tmp_path) -> None:
    store = ReplayStore(CANONICAL_SCHEMA, tmp_path)
    await store.start()
    await store.append(pa.RecordBatch.from_pylist(
        [_row("session", "turn", 0)],
        schema=CANONICAL_SCHEMA,
    ))
    await store.seal()
    first = [row async for batch in store.batches() for row in batch.to_pylist()]
    second = [row async for batch in store.batches() for row in batch.to_pylist()]
    assert first == second
    await store.close()
    assert not list(tmp_path.iterdir())


async def test_arrow_replay_store_rejects_non_contiguous_sessions(tmp_path) -> None:
    store = ReplayStore(CANONICAL_SCHEMA, tmp_path)
    await store.start()
    await store.append(pa.RecordBatch.from_pylist(
        [_row("a", "a-0", 0), _row("b", "b-0", 0)],
        schema=CANONICAL_SCHEMA,
    ))
    with pytest.raises(ValueError, match="not contiguous"):
        await store.append(pa.RecordBatch.from_pylist(
            [_row("a", "a-1", 1)],
            schema=CANONICAL_SCHEMA,
        ))
    await store.close()
