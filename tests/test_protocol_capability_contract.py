from __future__ import annotations

import pytest

from perf_benchmark.application.canonical_protocol import (
    ProtocolCompatibilityError,
    declared_protocol_capabilities,
    validate_protocol_input_kind,
    validate_protocol_record,
)
from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
)
from perf_benchmark.protocols.openai_responses import OpenAIResponsesEncoder


def test_protocol_capabilities_are_queryable_and_frozen() -> None:
    capabilities = declared_protocol_capabilities("openai-multimodal")

    assert capabilities["input_kinds"] == ("chat",)
    assert "image" in capabilities["media"]["kinds"]
    assert "delta" in capabilities["stream_events"]
    assert "api-key" in capabilities["authentication"]
    with pytest.raises(TypeError):
        capabilities["streaming"] = "unsupported"


def test_static_protocol_input_mismatch_is_rejected_before_io() -> None:
    with pytest.raises(ProtocolCompatibilityError):
        validate_protocol_input_kind(CanonicalInputKind.EMBEDDING, "openai-chat")


def test_non_stream_protocol_declares_no_stream_events() -> None:
    assert declared_protocol_capabilities("openai-embeddings")["stream_events"] == ()


@pytest.mark.parametrize(
    ("model_input", "metadata", "feature"),
    (
        (
            ChatInput((Message("assistant", "calling", {"tool_calls": ({"id": "1", "function": {"name": "lookup"}},)}),)),
            {},
            "tool_calls",
        ),
        (
            ChatInput((Message("tool", "result", {"tool_call_id": "1"}),)),
            {},
            "tool_results",
        ),
        (
            ChatInput((Message("user", "hello"),)),
            {"request_controls": {"temperature": 0.2}},
            "temperature",
        ),
    ),
)
def test_selected_record_semantics_require_explicit_protocol_capabilities(
    model_input, metadata, feature
) -> None:
    record = CanonicalWorkloadRecord(
        source_request_id="selected",
        model_input=model_input,
        input_kind=CanonicalInputKind.CHAT,
        source_order=0,
        metadata=metadata,
    )

    with pytest.raises(ProtocolCompatibilityError, match=feature) as captured:
        validate_protocol_record(
            record,
            "openai-responses",
            declared_protocol_capabilities("openai-responses"),
            sequence_id="sequence-1",
            turn_ordinal=3,
            semantic_validator=OpenAIResponsesEncoder.validate_input,
        )
    assert captured.value.context == {
        "sequence_id": "sequence-1",
        "turn_ordinal": 3,
        "capability_code": "openai-responses:request-semantics" if feature != "temperature" else "openai-responses:request-controls",
    }


def test_selected_record_honors_declared_request_controls() -> None:
    record = CanonicalWorkloadRecord(
        source_request_id="selected",
        model_input=ChatInput((Message("user", "hello"),)),
        input_kind=CanonicalInputKind.CHAT,
        source_order=0,
        metadata={"request_controls": {"temperature": 0.2}},
    )

    validate_protocol_record(
        record,
        "openai-chat",
        {"input_kinds": ("chat",), "record_controls": ("temperature",)},
    )
