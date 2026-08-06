from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any, Mapping

from perf_benchmark.core.models import ChatInput, Message, NormalizedRequest
from perf_benchmark.datasets.io.readers import RawRecord
from perf_benchmark.datasets.batches import normalize_raw_json_batch
from perf_benchmark.datasets.adapters.openai_vectors import _mapping, _stable_id, _integer, _time


_RESERVED_BODY = frozenset(
    {"messages", "model", "max_tokens", "tools", "tool_choice", "stream", "stream_options"}
)
_RESERVED_HEADERS = frozenset(
    {
        "authorization", "proxy-authorization", "cookie", "set-cookie",
        "content-type", "content-length", "connection", "keep-alive",
        "proxy-authenticate", "te", "trailer", "transfer-encoding", "upgrade",
    }
)


class ProductionTraceNormalizer:
    name = "production-trace"
    version = "2"

    def __init__(
        self,
        *,
        body_allowlist: tuple[str, ...],
        header_allowlist: tuple[str, ...],
        max_record_bytes: int,
        hmac_key: str,
    ) -> None:
        if max_record_bytes <= 0 or not hmac_key:
            raise ValueError("production trace bounds and HMAC key are required")
        forbidden_body = _RESERVED_BODY.intersection(body_allowlist)
        forbidden_headers = _RESERVED_HEADERS.intersection(
            item.lower() for item in header_allowlist
        )
        if forbidden_body or forbidden_headers:
            raise ValueError(
                "production trace allowlist contains reserved fields: "
                f"body={sorted(forbidden_body)}, headers={sorted(forbidden_headers)}"
            )
        self.body_allowlist, self.header_allowlist, self.max_record_bytes, self.hmac_key = (
            frozenset(body_allowlist), frozenset(item.lower() for item in header_allowlist),
            max_record_bytes, hmac_key.encode(),
        )

    def normalize_batch(self, batch):
        return normalize_raw_json_batch(batch, self._normalize)

    def normalize(self, raw: RawRecord) -> NormalizedRequest:
        return self._normalize(raw.value, raw.source_ref)

    def _normalize(self, value: object, source_ref: str) -> NormalizedRequest:
        if not isinstance(value, Mapping):
            raise ValueError(f"{source_ref}: production trace record must be an object")
        encoded = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        if len(encoded) > self.max_record_bytes:
            raise ValueError(
                f"{source_ref}: production trace record exceeds max_record_bytes; "
                f"observed={len(encoded)}, configured={self.max_record_bytes}"
            )
        row = dict(value)
        body = _mapping(row.get("request_body")) or row
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            raise ValueError(f"{source_ref}: production trace is missing messages")
        unknown_body = set(body).difference(self.body_allowlist).difference(_RESERVED_BODY)
        if unknown_body:
            raise ValueError(
                f"{source_ref}: production trace body fields are not allowlisted: "
                f"{sorted(unknown_body)}"
            )
        headers = _mapping(row.get("headers")) or {}
        header_names = tuple(str(key).lower() for key in headers)
        duplicates = {name for name in header_names if header_names.count(name) > 1}
        if duplicates:
            raise ValueError(
                f"{source_ref}: duplicate normalized header names: {sorted(duplicates)}"
            )
        normalized_headers = {
            name: str(value) for name, value in zip(header_names, headers.values())
        }
        forbidden_headers, unknown_headers = (
            _RESERVED_HEADERS.intersection(normalized_headers),
            set(normalized_headers).difference(self.header_allowlist),
        )
        if forbidden_headers or unknown_headers:
            raise ValueError(
                f"{source_ref}: production trace headers rejected; "
                f"reserved={sorted(forbidden_headers)}, not_allowlisted={sorted(unknown_headers)}"
            )
        request_id, header_digests, overrides, model = (
            str(row.get("request_id") or row.get("id") or _stable_id(source_ref)),
            {name: hmac.new(self.hmac_key, value.encode(), hashlib.sha256).hexdigest()
             for name, value in sorted(normalized_headers.items())},
            {key: body[key] for key in sorted(self.body_allowlist) if key in body},
            row.get("model") or body.get("model"),
        )
        metadata: dict[str, Any] = {
            "trace_schema_version": "1",
            "trace_redaction_policy": "trace-envelope-v1",
            "trace_digest": hashlib.sha256(encoded).hexdigest(),
            "trace_header_digests": header_digests,
            "trace_header_names": tuple(sorted(normalized_headers)),
            "trace_body_overrides": overrides,
        }
        if model not in (None, ""):
            metadata["trace_model"] = str(model)
        return NormalizedRequest(
            source_request_id=request_id,
            input=ChatInput(
                messages=tuple(
                    Message(
                        str(message["role"]),
                        message.get("content"),
                        {
                            str(key): value
                            for key, value in message.items()
                            if key not in {"role", "content"}
                        },
                    )
                    for message in messages
                ),
                tools=tuple(body.get("tools") or ()),
                tool_choice=body.get("tool_choice"),
            ),
            user_key=None,
            conversation_key=None,
            created_at=_time(row.get("timestamp") or row.get("created_at")),
            completed_at=None,
            stable_sequence=None,
            expected_input_tokens=None,
            expected_output_tokens=_integer(body.get("max_tokens")),
            metadata=metadata,
        )
