from __future__ import annotations

import json
from typing import Any, Mapping

import orjson
import pyarrow as pa

from perf_benchmark.core.models import (
    ChatInput,
    MediaReference,
    Message,
    NormalizedRequest,
    RequestTemplate,
    TextPart,
)
from perf_benchmark.datasets.adapters.common import (
    as_mapping as _as_mapping,
    optional_int as _optional_int,
    optional_text as _optional_str,
    parse_time as _parse_time,
    stable_id as _stable_id,
)
from perf_benchmark.datasets.io.readers import RawRecord
from perf_benchmark.datasets.batches import normalized_batch, normalized_values_batch
from perf_benchmark.datasets.pipeline.serde import datetime_to_ns, request_to_json


class OpenAIMessagesNormalizer:
    name = "openai-messages"
    version = "3"

    def normalize_batch(self, batch: pa.RecordBatch) -> pa.RecordBatch:
        if type(self).normalize is not OpenAIMessagesNormalizer.normalize:
            source_refs = batch.column("source_ref")
            raw_json = batch.column("raw_json")
            return normalized_batch(
                (
                    source_refs[index].as_py(),
                    self.normalize(
                        RawRecord(json.loads(raw_json[index].as_py()), source_refs[index].as_py())
                    ),
                )
                for index in range(batch.num_rows)
            )
        source_refs = batch.column("source_ref")
        raw_json = batch.column("raw_json")
        return normalized_values_batch(
            self.normalize_json(raw_json[index].as_py(), source_refs[index].as_py())
            for index in range(batch.num_rows)
        )

    def normalize_json(self, raw_value: str | bytes, source_ref: str) -> tuple[object, ...]:
        raw_bytes = raw_value if isinstance(raw_value, bytes) else raw_value.encode("utf-8")
        row = orjson.loads(raw_bytes)
        if not isinstance(row, dict):
            raise ValueError(f"{source_ref}: expected an object")
        body = _request_body_mapping(row, source_ref)
        messages = body.get("messages", row.get("messages"))
        if not isinstance(messages, list) or not messages:
            raise ValueError(f"{source_ref}: missing messages")
        usage = _usage(row)
        input_tokens = _optional_int(usage.get("prompt_tokens"))
        completion_tokens = _optional_int(usage.get("completion_tokens"))
        requested_max = _optional_int(body.get("max_tokens"))
        normalized = self._normalize(row, source_ref)
        source_request_id = str(row.get("id") or _stable_id(source_ref))
        created_ns = datetime_to_ns(_parse_time(row.get("created") or row.get("created_at")))
        completed_ns = datetime_to_ns(
            _parse_time(row.get("response_completed_at") or row.get("completed_at"))
        )
        metadata_json = orjson.dumps({"source_ref": source_ref})
        request_json = request_to_json(
            RequestTemplate(
                source_request_id=normalized.source_request_id,
                input=normalized.input,
                expected_input_tokens=normalized.expected_input_tokens,
                max_output_tokens=normalized.expected_output_tokens,
                historical_created_at=normalized.created_at,
                historical_completed_at=normalized.completed_at,
                metadata=normalized.metadata,
            )
        )
        return (
            source_ref,
            source_request_id,
            _optional_str(row.get("token_name") or row.get("user_id")),
            _optional_str(row.get("conversation_id") or row.get("conversation_key")),
            created_ns,
            completed_ns,
            _optional_int(row.get("sequence")),
            input_tokens,
            requested_max or completion_tokens,
            request_json,
            metadata_json,
        )

    def normalize(self, raw: RawRecord) -> NormalizedRequest:
        return self._normalize(raw.value, raw.source_ref)

    def _normalize(self, value: object, source_ref: str) -> NormalizedRequest:
        if not isinstance(value, Mapping):
            raise ValueError(f"{source_ref}: expected an object")
        row = dict(value)
        body = _request_body_mapping(row, source_ref)
        messages = body.get("messages", row.get("messages"))
        if not isinstance(messages, list) or not messages:
            raise ValueError(f"{source_ref}: missing messages")

        request_id = str(row.get("id") or _stable_id(source_ref))
        usage = _usage(row)
        input_tokens, output_tokens = (
            _optional_int(usage.get("prompt_tokens")),
            _optional_int(usage.get("completion_tokens")),
        )
        requested_max = _optional_int(body.get("max_tokens"))

        return NormalizedRequest(
            source_request_id=request_id,
            input=ChatInput(
                messages=tuple(
                    Message(
                        str(message["role"]),
                        _content_parts(message.get("content"), source_ref),
                        {
                            str(key): item
                            for key, item in message.items()
                            if key not in {"role", "content"}
                        },
                    )
                    for message in messages
                ),
                tools=tuple(body.get("tools") or ()),
                tool_choice=body.get("tool_choice"),
            ),
            user_key=_optional_str(row.get("token_name") or row.get("user_id")),
            conversation_key=_optional_str(
                row.get("conversation_id") or row.get("conversation_key")
            ),
            created_at=_parse_time(row.get("created") or row.get("created_at")),
            completed_at=_parse_time(row.get("response_completed_at") or row.get("completed_at")),
            stable_sequence=_optional_int(row.get("sequence")),
            expected_input_tokens=input_tokens,
            expected_output_tokens=requested_max or output_tokens,
            metadata={"source_ref": source_ref},
        )


def _usage(row: Mapping[str, Any]) -> Mapping[str, Any]:
    usage = row.get("usage")
    if isinstance(usage, Mapping):
        return usage
    response = _as_mapping(row.get("response_body"))
    return response["usage"] if response and isinstance(response.get("usage"), Mapping) else {}


def _request_body_mapping(row: Mapping[str, Any], source_ref: str) -> Mapping[str, Any]:
    body = row.get("request_body")
    if body is None:
        return row
    if isinstance(body, Mapping):
        return body
    if isinstance(body, (str, bytes)):
        try:
            decoded = orjson.loads(body)
        except orjson.JSONDecodeError as error:
            raise ValueError(f"{source_ref}: invalid request_body JSON") from error
        if isinstance(decoded, Mapping):
            return decoded
        raise ValueError(f"{source_ref}: request_body must be an object")
    raise ValueError(f"{source_ref}: request_body must be an object")


def _content_parts(value: object, source_ref: str):
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        raise ValueError(f"{source_ref}: message content must be text or content parts")
    parts = []
    for item in value:
        if not isinstance(item, Mapping):
            raise ValueError(f"{source_ref}: content part must be an object")
        kind = item.get("type")
        if kind in {"text", "input_text"}:
            text = item.get("text")
            if not isinstance(text, str):
                raise ValueError(f"{source_ref}: text content part is missing text")
            parts.append(TextPart(text))
            continue
        media_kind, uri, mime = _media_part(item)
        if media_kind is None or not isinstance(uri, str) or not uri:
            raise ValueError(f"{source_ref}: unsupported content part {kind!r}")
        parts.append(MediaReference(media_kind, uri, mime_type=mime, source_uri=uri))
    return tuple(parts)


def _media_part(item: Mapping[str, Any]) -> tuple[str | None, object, str | None]:
    kind = item.get("type")
    if kind in {"image_url", "input_image"}:
        value = item.get("image_url")
        uri = value.get("url") if isinstance(value, Mapping) else value
        return "image", uri, None
    if kind in {"audio_url", "input_audio"}:
        value = item.get("audio_url") or item.get("input_audio")
        uri = value.get("url") if isinstance(value, Mapping) else value
        if uri is None and isinstance(value, Mapping):
            uri = value.get("data")
        media_format = value.get("format") if isinstance(value, Mapping) else None
        return "audio", uri, None if not media_format else f"audio/{media_format}"
    if kind in {"video_url", "input_video"}:
        value = item.get("video_url")
        uri = value.get("url") if isinstance(value, Mapping) else value
        return "video", uri, None
    return None, None, None
