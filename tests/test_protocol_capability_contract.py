from __future__ import annotations

import pytest

from perf_benchmark.application.canonical_protocol import (
    ProtocolCompatibilityError,
    declared_protocol_capabilities,
    validate_protocol_input_kind,
)
from perf_benchmark.datasets.preparation import CanonicalInputKind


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
