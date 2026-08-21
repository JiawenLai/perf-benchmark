from __future__ import annotations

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
    logical_request_ordinal: int = 0,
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
        logical_request_ordinal=logical_request_ordinal,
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
    "validate_protocol_input_kind", "declared_protocol_capabilities",
]
