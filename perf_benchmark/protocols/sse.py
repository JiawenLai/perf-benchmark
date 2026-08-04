"""Streaming Server-Sent Events framing."""

from __future__ import annotations

from dataclasses import dataclass

from perf_benchmark.core.errors import SSEFramingError
from perf_benchmark.protocols.http import HttpResponseChunk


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
        if len(self._buffer) > self._max_buffer_bytes:
            raise SSEFramingError("SSE frame exceeds buffer limit", context={"buffer_bytes": len(self._buffer), "max_buffer_bytes": self._max_buffer_bytes})
        frames: list[SSEFrame] = []
        while True:
            boundary = _find_boundary(self._buffer)
            if boundary is None:
                break
            end, separator_length = boundary
            raw = bytes(self._buffer[:end])
            del self._buffer[: end + separator_length]
            frame = self._parse(raw, chunk.received_offset_ns)
            if frame is not None:
                frames.append(frame)
        return tuple(frames)

    def finish(self, offset_ns: int | None = None) -> tuple[SSEFrame, ...]:
        if self._buffer.strip(b"\r\n \t"):
            raise SSEFramingError("incomplete SSE frame at end of response")
        self._buffer.clear()
        return ()

    @staticmethod
    def _parse(raw: bytes, offset_ns: int) -> SSEFrame | None:
        event: str | None = None
        data_lines: list[bytes] = []
        for line in raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n"):
            if not line or line.startswith(b":"):
                continue
            field, separator, value = line.partition(b":")
            if not separator:
                value = b""
            elif value.startswith(b" "):
                value = value[1:]
            if field == b"event":
                event = value.decode("utf-8", errors="replace")
            elif field == b"data":
                data_lines.append(value)
        if not data_lines and event is None:
            return None
        return SSEFrame(event, b"\n".join(data_lines), offset_ns)


def _find_boundary(buffer: bytearray) -> tuple[int, int] | None:
    candidates: list[tuple[int, int]] = []
    for marker in (b"\n\n", b"\r\r", b"\r\n\r\n"):
        index = buffer.find(marker)
        if index >= 0:
            candidates.append((index, len(marker)))
    return min(candidates) if candidates else None
