from __future__ import annotations

import base64

from perf_benchmark.core.models import MediaReference, TextPart


def openai_chat_content(value):
    if isinstance(value, str):
        return value
    return [_chat_part(part) for part in value]


def openai_responses_content(value):
    if isinstance(value, str):
        return value
    result = []
    for part in value:
        if isinstance(part, TextPart):
            result.append({"type": "input_text", "text": part.text})
        elif isinstance(part, MediaReference) and part.kind == "image":
            result.append({"type": "input_image", "image_url": _data_uri(part)})
        else:
            raise ValueError("OpenAI Responses supports text and prepared image content only")
    return result


def _chat_part(part):
    if isinstance(part, TextPart):
        return {"type": "text", "text": part.text}
    if not isinstance(part, MediaReference):
        raise TypeError(f"unsupported canonical content part: {type(part)!r}")
    if part.kind == "image":
        return {"type": "image_url", "image_url": {"url": _data_uri(part)}}
    if part.kind == "audio":
        return {
            "type": "input_audio",
            "input_audio": {
                "data": _base64(part),
                "format": _media_format(part),
            },
        }
    if part.kind == "video":
        return {"type": "video_url", "video_url": {"url": _data_uri(part)}}
    raise ValueError(f"unsupported media kind: {part.kind!r}")


def _base64(reference: MediaReference) -> str:
    if reference.payload is None:
        raise ValueError(
            "media payload was not prefetched; request encoding cannot perform target-event-loop I/O"
        )
    return base64.b64encode(reference.payload).decode("ascii")


def _data_uri(reference: MediaReference) -> str:
    return f"data:{reference.mime_type or 'application/octet-stream'};base64,{_base64(reference)}"


def _media_format(reference: MediaReference) -> str:
    return (reference.mime_type or "application/octet-stream").partition("/")[2]
