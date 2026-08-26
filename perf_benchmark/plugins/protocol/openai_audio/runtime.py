"""Protocol Plugin runtime for OpenAI audio requests."""

from dataclasses import dataclass
from typing import Any, Mapping
from perf_benchmark.core.models import AudioInput, MediaReference
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.protocols.http import (
    HttpRequest,
    MultipartBody,
    MultipartFile,
    ProtocolDecodeError,
)
from perf_benchmark.plugins.protocol.common.chat_runtime import (
    FirstOutputReceived,
    OpenAIChatClient,
    OpenAIChatDecoder,
    OpenAIChatTarget,
    ResponseCompleted,
    ResponseEvent,
    TextDelta,
)


@dataclass(frozen=True, slots=True)
class OpenAIAudioTarget(OpenAIChatTarget):
    endpoint: str = "/v1/audio/transcriptions"


class OpenAIAudioEncoder:
    _RESERVED = {"model", "file", "stream", "stream_include_usage", "max_tokens"}

    def encode(self, spec: RequestSpec, target: OpenAIAudioTarget) -> HttpRequest:
        if not isinstance(spec.input, AudioInput):
            raise TypeError("OpenAI audio requires AudioInput")
        conflicting = self._RESERVED.intersection(target.extra_body)
        if conflicting:
            raise ValueError(f"extra body overrides reserved fields: {sorted(conflicting)}")
        media = spec.input.media
        if not isinstance(media, MediaReference):
            raise TypeError("OpenAI audio requires a materialized Media Reference")
        if media.payload is None:
            raise ValueError(
                "audio payload was not prefetched; request encoding cannot perform target-event-loop I/O"
            )
        fields = {
            "model": target.model,
            "stream": str(target.stream).lower(),
            "stream_include_usage": str(target.stream).lower(),
        }
        if spec.max_output_tokens is not None:
            fields["max_tokens"] = str(spec.max_output_tokens)
        fields.update({key: _field_text(value) for key, value in target.extra_body.items()})
        audio_format = (media.mime_type or "audio/wav").partition("/")[2].lower().lstrip(".")
        filename = f"{media.sha256 or 'audio'}.{audio_format}"
        file = MultipartFile(
            "file",
            None,
            filename,
            {"mp3": "audio/mpeg", "m4a": "audio/mp4"}.get(audio_format, f"audio/{audio_format}"),
            media.payload,
        )
        return HttpRequest(
            url=f"{target.base_url.rstrip('/')}/{target.endpoint.lstrip('/')}",
            headers={},
            multipart_body=MultipartBody(fields, (file,)),
        )


class OpenAIAudioDecoder(OpenAIChatDecoder):
    def _decode_non_stream(self, data: Mapping[str, Any], offset_ns: int) -> list[ResponseEvent]:
        if data.get("choices"):
            return super()._decode_non_stream(data, offset_ns)
        text = data.get("text")
        if not isinstance(text, str):
            raise ProtocolDecodeError("audio response has no transcription text")
        return [
            FirstOutputReceived(offset_ns),
            TextDelta(text, offset_ns),
            ResponseCompleted(offset_ns),
        ]


class OpenAIAudioClient(OpenAIChatClient):
    encoder_type = OpenAIAudioEncoder
    decoder_type = OpenAIAudioDecoder


def _field_text(value: Any) -> str:
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (str, int, float)):
        return str(value)
    raise TypeError("multipart extra body values must be scalar")
