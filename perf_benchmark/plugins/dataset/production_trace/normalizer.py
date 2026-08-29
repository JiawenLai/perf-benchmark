"""production-trace Record Normalizer owned by the Dataset Plugin package."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, field_validator
from typing import Annotated

from perf_benchmark.core.models import ChatInput
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
)
from perf_benchmark.datasets.preparation.profile_contract import (
    ProfileInputBatch,
    ProfileNormalizationResult,
    canonical_result,
)
from perf_benchmark.datasets.preparation import profiles as profile_support


class ProductionTraceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    body_allowlist: tuple[StrictStr, ...] = ()
    header_allowlist: tuple[StrictStr, ...] = ()
    max_record_bytes: Annotated[StrictInt, Field(gt=0)] = 1024 * 1024
    hmac_key: StrictStr = Field(min_length=1)

    @field_validator("body_allowlist", "header_allowlist", mode="before")
    @classmethod
    def _tuple_allowlists(cls, value: object) -> object:
        # Catalog Activation dumps JSON (lists); provider binding re-validates.
        if isinstance(value, list):
            return tuple(value)
        return value


class ProductionTraceRecordNormalizer:
    _CANONICAL_BODY = frozenset(
        {"messages", "model", "max_tokens", "tools", "tool_choice"}
    )
    _RESERVED_BODY = frozenset(
        {
            *_CANONICAL_BODY,
            "stream",
            "stream_options",
            "tool_choice",
            "tools",
        }
    )
    _RESERVED_HEADERS = frozenset(
        {
            "authorization",
            "connection",
            "content-length",
            "content-type",
            "cookie",
            "keep-alive",
            "proxy-authenticate",
            "proxy-authorization",
            "set-cookie",
            "te",
            "trailer",
            "transfer-encoding",
            "upgrade",
        }
    )

    def __init__(self, settings: Mapping[str, Any]) -> None:
        body_allowlist = tuple(settings["body_allowlist"])
        header_allowlist = tuple(item.lower() for item in settings["header_allowlist"])
        if any(not name for name in body_allowlist) or len(body_allowlist) != len(
            set(body_allowlist)
        ):
            raise ValueError("production trace body allowlist names must be unique and non-empty")
        if any(not name for name in header_allowlist) or len(header_allowlist) != len(
            set(header_allowlist)
        ):
            raise ValueError("production trace header allowlist names must be unique and non-empty")
        forbidden_body = self._RESERVED_BODY.intersection(body_allowlist).union(
            name for name in body_allowlist if _sensitive_control_name(name)
        )
        forbidden_headers = self._RESERVED_HEADERS.intersection(header_allowlist)
        if forbidden_body or forbidden_headers:
            raise ValueError(
                "production trace allowlist contains reserved fields: "
                f"body={sorted(forbidden_body)}, headers={sorted(forbidden_headers)}"
            )
        self.body_allowlist = frozenset(body_allowlist)
        self.header_allowlist = frozenset(header_allowlist)
        self.max_record_bytes = settings["max_record_bytes"]
        self.hmac_key = settings["hmac_key"].encode()

    def normalize(self, batch: ProfileInputBatch) -> ProfileNormalizationResult:
        return canonical_result(
            batch,
            (self._normalize(batch, index) for index in range(batch.records.num_rows)),
            accepted_source_counts=profile_support._accepted_one_per_source(batch),
        )

    def _normalize(self, batch: ProfileInputBatch, index: int) -> CanonicalWorkloadRecord:
        source_ref = batch.context.source_references[index]
        row = profile_support._row(batch, index)
        encoded = json.dumps(
            row,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        if len(encoded) > self.max_record_bytes:
            raise ValueError(
                f"{source_ref}: production trace record exceeds max_record_bytes"
            )

        body_value = row.get("request_body")
        if not isinstance(body_value, Mapping):
            raise ValueError(f"{source_ref}: request_body must be an object")
        body = dict(body_value)
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            raise ValueError(f"{source_ref}: production trace is missing messages")
        unknown_body = set(body).difference(self.body_allowlist, self._CANONICAL_BODY)
        if unknown_body:
            raise ValueError(
                f"{source_ref}: production trace body fields are not allowlisted: "
                f"{sorted(str(name) for name in unknown_body)}"
            )
        overrides = {
            name: _trace_scalar(body[name], name, source_ref)
            for name in sorted(self.body_allowlist)
            if name in body
        }

        headers_value = row.get("headers", {})
        if not isinstance(headers_value, Mapping):
            raise ValueError(f"{source_ref}: headers must be an object")
        normalized_headers: dict[str, str] = {}
        for raw_name, raw_value in headers_value.items():
            name = str(raw_name).lower()
            if name in normalized_headers:
                raise ValueError(
                    f"{source_ref}: duplicate normalized header names: {name!r}"
                )
            if not isinstance(raw_value, str):
                raise ValueError(f"{source_ref}: header {name!r} must have a text value")
            normalized_headers[name] = raw_value
        forbidden_headers = self._RESERVED_HEADERS.intersection(normalized_headers)
        unknown_headers = set(normalized_headers).difference(self.header_allowlist)
        if forbidden_headers or unknown_headers:
            raise ValueError(
                f"{source_ref}: production trace headers rejected; "
                f"reserved={sorted(forbidden_headers)}, "
                f"not_allowlisted={sorted(unknown_headers)}"
            )

        request_id = profile_support._required_text(row, "request_id", source_ref)
        created = profile_support._required_datetime(row, "timestamp", source_ref)
        model = body.get("model")
        if model is not None and (not isinstance(model, str) or not model):
            raise ValueError(f"{source_ref}: model must be non-empty text")
        metadata: dict[str, Any] = {
            "trace_schema_version": "1",
            "trace_redaction_policy": "trace-envelope-v1",
            "trace_digest": hashlib.sha256(encoded).hexdigest(),
            "trace_header_digests": {
                name: hmac.new(
                    self.hmac_key, value.encode(), hashlib.sha256
                ).hexdigest()
                for name, value in sorted(normalized_headers.items())
            },
            "trace_header_names": tuple(sorted(normalized_headers)),
            "trace_body_overrides": overrides,
        }
        if model is not None:
            metadata["trace_model"] = model
        tools_value = body.get("tools")
        if tools_value is None:
            tools: tuple[Mapping[str, Any], ...] = ()
        elif not isinstance(tools_value, list):
            raise ValueError(f"{source_ref}: tools must be an array")
        else:
            tools = tuple(_trace_json(item, source_ref) for item in tools_value)
            if not all(isinstance(item, Mapping) for item in tools):
                raise ValueError(f"{source_ref}: tools must be an array of objects")
        tool_choice = (
            None
            if body.get("tool_choice") is None
            else _trace_json(body["tool_choice"], source_ref)
        )
        return CanonicalWorkloadRecord(
            source_request_id=request_id,
            request_projection_id=request_id,
            input_kind=CanonicalInputKind.CHAT,
            source_order=batch.context.source_orders[index],
            source_created_at=created,
            requested_output_limit=profile_support._optional_non_negative_int(
                body.get("max_tokens"), source_ref
            ),
            model_input=ChatInput(
                tuple(_trace_message(message, source_ref) for message in messages),
                tools=tools,
                tool_choice=tool_choice,
            ),
            metadata=metadata,
        )


def _trace_message(value: object, source_ref: str):
    from perf_benchmark.core.models import Message

    if not isinstance(value, Mapping):
        raise ValueError(f"{source_ref}: each trace message must be an object")
    extras = {}
    for key, item in value.items():
        if key in {"role", "content"}:
            continue
        name = str(key)
        if _sensitive_control_name(name):
            raise ValueError(
                f"{source_ref}: trace message contains a forbidden field {name!r}"
            )
        extras[name] = _trace_json(item, source_ref)
    role = value.get("role")
    content = value.get("content")
    if not isinstance(role, str) or not role:
        raise ValueError(f"{source_ref}: trace message role must be non-empty text")
    return Message(role, profile_support._content(content, source_ref), extras)


def _trace_json(value: object, source_ref: str) -> Any:
    if isinstance(value, Mapping):
        result = {}
        for key, item in value.items():
            name = str(key)
            if _sensitive_control_name(name):
                raise ValueError(
                    f"{source_ref}: trace structure contains a forbidden field {name!r}"
                )
            result[name] = _trace_json(item, source_ref)
        return result
    if isinstance(value, (list, tuple)):
        return tuple(_trace_json(item, source_ref) for item in value)
    return value


def _trace_scalar(value: object, name: str, source_ref: str) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    raise ValueError(
        f"{source_ref}: allowlisted production trace control {name!r} must be scalar"
    )


def _sensitive_control_name(name: str) -> bool:
    compact = "".join(character for character in name.lower() if character.isalnum())
    return (
        any(
            marker in compact
            for marker in (
                "authorization",
                "credential",
                "password",
                "secret",
                "token",
            )
        )
        or compact.endswith("apikey")
        or compact.endswith(("privatekey", "hmackey", "clientkey", "signingkey"))
    )


__all__ = [
    "ProductionTraceRecordNormalizer",
    "ProductionTraceSettings",
]
