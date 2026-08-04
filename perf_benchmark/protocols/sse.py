# Streaming Server-Sent Events framing.

from __future__ import annotations

import re
from dataclasses import dataclass

from perf_benchmark.core.errors import SSEFramingError
from perf_benchmark.protocols.http import HttpResponseChunk


_BOUNDARY = re.compile(br"(?:\r\n|\r(?!\n)|\n){2}")


@dataclass(frozen=True, slots=True)
class SSEFrame:
    event: str | None
    data: bytes
    received_offset_ns: int


class SSEFramer:
    def __init__(self, *, max_buffer_bytes: int = 8 * 1024 * 1024) -> None:
        self._buffer = bytearray()
        self._max_buffer_bytes = max_buffer_bytes

    def feed(self, chunk: HttpResponseChunk) -> tuple[SSEFrame, ...]:
        self._buffer.extend(chunk.data)
        frames: list[SSEFrame] = []
        while match := _BOUNDARY.search(self._buffer):
            end, separator_length = match.start(), len(match.group())
            raw = bytes(self._buffer[:end])
            del self._buffer[: end + separator_length]
            frame = self._parse(raw, chunk.received_offset_ns)
            if frame is not None:
                frames.append(frame)
        if len(self._buffer) > self._max_buffer_bytes:
            raise SSEFramingError(
                "SSE frame exceeds buffer limit",
                context={
                    "buffer_bytes": len(self._buffer),
                    "max_buffer_bytes": self._max_buffer_bytes,
                },
            )
        return tuple(frames)

    def finish(self, offset_ns: int | None = None) -> None:
        if self._buffer.strip(b"\r\n \t"):
            raise SSEFramingError(
                "incomplete SSE frame at end of response",
                context={"buffer_bytes": len(self._buffer), "received_offset_ns": offset_ns},
            )
        self._buffer.clear()

    @staticmethod
    def _parse(raw: bytes, offset_ns: int) -> SSEFrame | None:
        event: str | None = None
        data_lines: list[bytes] = []
        for line in raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n"):
            if not line or line.startswith(b":"):
                continue
            field, _, value = line.partition(b":")
            value = value.removeprefix(b" ")
            if field == b"event":
                event = value.decode("utf-8", errors="replace")
            elif field == b"data":
                data_lines.append(value)
        return (
            SSEFrame(event, b"\n".join(data_lines), offset_ns)
            if data_lines or event is not None
            else None
        )
