from __future__ import annotations

import pytest
from pathlib import Path

from perf_benchmark.application.canonical_protocol import (
    ProtocolCompatibilityError,
    validate_protocol_input_kind,
    validate_protocol_record,
)
from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
)
from perf_benchmark.plugins.protocol.openai_responses.runtime import OpenAIResponsesEncoder
from perf_benchmark.plugins.catalog import frozen_catalog
from perf_benchmark.plugins.contracts import DefinitionCompileContext


def _capabilities(plugin: str):
    catalog = frozen_catalog()
    activation = catalog.activate(
        {"name": "protocol", "plugin": plugin, "config": {"base_url": "http://target"}},
        expected_scope="run",
    )
    return catalog.create_provider(
        activation, "protocol", DefinitionCompileContext(Path("facts.sqlite"))
    ).capabilities


def test_protocol_capabilities_are_queryable_and_frozen() -> None:
    capabilities = _capabilities("builtin/openai-multimodal")

    assert capabilities["input_kinds"] == ("chat",)
    assert "image" in capabilities["media"]["kinds"]
    assert capabilities["output_chunks"] is True
    with pytest.raises(TypeError):
        capabilities["streaming"] = "unsupported"


def test_static_protocol_input_mismatch_is_rejected_before_io() -> None:
    with pytest.raises(ProtocolCompatibilityError):
        validate_protocol_input_kind(
            CanonicalInputKind.EMBEDDING, "builtin/openai-chat", _capabilities("builtin/openai-chat")
        )


def test_non_stream_protocol_declares_no_stream_events() -> None:
    assert _capabilities("builtin/openai-embeddings")["output_chunks"] is False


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
            "builtin/openai-responses",
            _capabilities("builtin/openai-responses"),
            sequence_id="sequence-1",
            turn_ordinal=3,
            semantic_validator=OpenAIResponsesEncoder.validate_input,
        )
    assert captured.value.context == {
        "sequence_id": "sequence-1",
        "turn_ordinal": 3,
        "capability_code": "builtin/openai-responses:request-semantics" if feature != "temperature" else "builtin/openai-responses:request-controls",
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
