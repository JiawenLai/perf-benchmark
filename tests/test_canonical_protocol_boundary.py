from __future__ import annotations

import pytest

from perf_benchmark.core.models import ChatInput, Message, TextPart
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    MediaLocator,
)
from perf_benchmark.application.preparation.canonical_protocol import (
    ProtocolCompatibilityError,
    encode_canonical_record,
    validate_protocol_input_kind,
)
from perf_benchmark.plugins.protocol.openai_chat.runtime import OpenAIChatEncoder, OpenAIChatTarget


def _record(content="hello") -> CanonicalWorkloadRecord:
    return CanonicalWorkloadRecord(
        source_request_id="source-1",
        model_input=ChatInput((Message("user", content),)),
        input_kind=CanonicalInputKind.CHAT,
        source_order=0,
        requested_output_limit=17,
    )


def test_static_input_kind_mismatch_fails_before_target_io():
    target_calls: list[str] = []

    with pytest.raises(ProtocolCompatibilityError, match="canonical input kind.*chat"):
        validate_protocol_input_kind(
            CanonicalInputKind.CHAT,
            "openai-embeddings",
            {"input_kinds": ("embedding",)},
        )

    assert target_calls == []


def test_protocol_encoder_consumes_canonical_request_controls():
    request = encode_canonical_record(
        _record(),
        protocol="openai-chat",
        capabilities={"input_kinds": ("chat",)},
        encoder=OpenAIChatEncoder(),
        target=OpenAIChatTarget(base_url="http://localhost", model="model"),
        run_id="run",
        trial_id="trial",
        request_id="request",
        attempt_id="attempt",
    )

    assert request.json_body["messages"] == [{"role": "user", "content": "hello"}]
    assert request.json_body["max_tokens"] == 17


def test_unmaterialized_media_fails_at_protocol_encoding_boundary():
    record = _record(
        (
            TextPart("inspect"),
            MediaLocator("image", "source://image/1", mime_type="image/png"),
        )
    )

    with pytest.raises(ProtocolCompatibilityError, match="record-specific protocol encoding"):
        encode_canonical_record(
            record,
            protocol="openai-chat",
            capabilities={"input_kinds": ("chat",)},
            encoder=OpenAIChatEncoder(),
            target=OpenAIChatTarget(base_url="http://localhost", model="model"),
            run_id="run",
            trial_id="trial",
            request_id="request",
            attempt_id="attempt",
        )
