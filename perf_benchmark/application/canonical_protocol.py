from __future__ import annotations

from collections.abc import Mapping

from perf_benchmark.core.errors import ProtocolError
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.datasets.preparation import CanonicalInputKind, CanonicalWorkloadRecord
from perf_benchmark.protocols.plugins import PROTOCOLS, protocol_capabilities


class ProtocolCompatibilityError(ProtocolError, ValueError):
    default_code = "protocol_compatibility_error"


def validate_protocol_input_kind(
    input_kind: CanonicalInputKind, protocol: str
) -> None:
    definition = PROTOCOLS.resolve(protocol)
    validate_protocol_capabilities(input_kind, protocol, definition.capabilities)


def validate_protocol_capabilities(
    input_kind: CanonicalInputKind, protocol: str, capabilities
) -> None:
    supported = tuple(
        CanonicalInputKind(value)
        for value in capabilities.get("input_kinds", ())
    )
    if input_kind not in supported:
        names = ", ".join(value.value for value in supported) or "none"
        raise ProtocolCompatibilityError(
            f"protocol {protocol!r} does not support canonical input kind "
            f"{input_kind.value!r}; supported: {names}"
        )


def validate_protocol_record(
    record: CanonicalWorkloadRecord,
    protocol: str,
    capabilities,
) -> None:
    """Reject selected request semantics the resolved Protocol would discard."""
    validate_protocol_capabilities(record.input_kind, protocol, capabilities)
    messages = getattr(record.model_input, "messages", ())
    requested = {
        name
        for present, name in (
            (getattr(record.model_input, "tools", ()), "tools"),
            (getattr(record.model_input, "tool_choice", None) is not None, "tool_choice"),
            (record.tool_calls or any(item.extra.get("tool_calls") is not None for item in messages), "tool_calls"),
            (any(item.role.__eq__("tool") or item.extra.get("tool_call_id") is not None for item in messages), "tool_results"),
        )
        if present
    }
    chat_features = tuple(sorted(requested.difference(capabilities.get("chat_features", ()))))
    controls = record.metadata.get("request_controls")
    request_controls = tuple(sorted(set(map(str, controls)).difference(capabilities.get("record_controls", ())))) if isinstance(controls, Mapping) and not set(capabilities.get("record_controls", ())).__contains__("*") else ()
    if controls and not isinstance(controls, Mapping):
        request_controls = ("request_controls",)
    if chat_features:
        raise ProtocolCompatibilityError(
            f"protocol {protocol!r} does not support selected chat features: "
            f"{', '.join(chat_features)}"
        )
    if request_controls:
        raise ProtocolCompatibilityError(
            f"protocol {protocol!r} does not support selected request controls: "
            f"{', '.join(request_controls)}"
        )


def declared_protocol_capabilities(protocol: str):
    """Expose the immutable Protocol contract for Web/CLI capability queries."""
    return protocol_capabilities(protocol)


def encode_canonical_record(
    record: CanonicalWorkloadRecord,
    *,
    protocol: str,
    encoder: object,
    target: object,
    run_id: str,
    trial_id: str,
    request_id: str,
    attempt_id: str,
    session_id: str | None = None,
    turn_id: str | None = None,
):
    validate_protocol_input_kind(record.input_kind, protocol)
    request = RequestSpec(
        run_id=run_id,
        trial_id=trial_id,
        request_id=request_id,
        attempt_id=attempt_id,
        source_request_id=record.source_request_id,
        session_id=session_id,
        turn_id=turn_id,
        input=record.model_input,
        max_output_tokens=record.requested_output_limit,
        metadata={
            "user_key": record.user_key,
            "historical_prompt_tokens": record.historical_usage.prompt_tokens,
            "historical_completion_tokens": record.historical_usage.completion_tokens,
            **dict(record.metadata),
        },
    )
    try:
        return encoder.encode(request, target)
    except ProtocolCompatibilityError:
        raise
    except (TypeError, ValueError) as error:
        raise ProtocolCompatibilityError(
            f"record-specific protocol encoding failed for {record.source_request_id!r}: {error}",
            cause=error,
        ) from error


__all__ = [
    "ProtocolCompatibilityError", "encode_canonical_record", "validate_protocol_capabilities",
    "validate_protocol_input_kind", "validate_protocol_record",
    "declared_protocol_capabilities",
]
