from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Iterator

from perf_benchmark.core.errors import ProtocolError
from perf_benchmark.runtime.http import ReceivedChunk

MAX_EVENT_BYTES = 1024 * 1024
_LINE_END = re.compile(rb"\r\n?|\n")


@dataclass(frozen=True, slots=True)
class SSEEvent:
    event: str
    data: str
    id: str
    retry: int | None
    received_ns: int


class SSEDecoder:
    """Incremental event framing; timestamps belong to input, never to decoding."""

    def __init__(self) -> None:
        self._line = bytearray()
        self._data: list[str] = []
        self._event = ""
        self._id = ""
        self._retry: int | None = None
        self._first_line = True
        self._after_cr = False
        self._event_bytes = 0
        self._closed = False

    def feed(self, chunk: ReceivedChunk) -> Iterator[SSEEvent]:
        if self._closed:
            raise RuntimeError("SSE decoder is finished")
        if not chunk.data:
            return
        start = int(self._after_cr and chunk.data.startswith(b"\n"))
        self._after_cr = False
        for ending in _LINE_END.finditer(chunk.data, start):
            self._append(chunk.data[start : ending.start()])
            encoding = "utf-8-sig" if self._first_line else "utf-8"
            line = self._line.decode(encoding, errors="replace")
            self._first_line = False
            self._line.clear()
            start = ending.end()
            self._after_cr = chunk.data[start - 1] == 13
            if not line:
                self._event_bytes = 0
                event = self._event or "message"
                self._event = ""
                if self._data:
                    data = "\n".join(self._data)
                    self._data.clear()
                    yield SSEEvent(event, data, self._id, self._retry, chunk.received_ns)
            elif not line.startswith(":"):
                field, _, value = line.partition(":")
                if value.startswith(" "):
                    value = value[1:]
                if field == "data":
                    self._data.append(value)
                elif field == "event":
                    self._event = value
                elif field == "id" and "\0" not in value:
                    self._id = value
                elif field == "retry" and value.isascii() and value.isdecimal():
                    self._retry = int(value)
        self._append(chunk.data[start:])
        self._after_cr = self._after_cr and start == len(chunk.data)

    def _append(self, fragment: bytes) -> None:
        # Count all field/comment bytes, excluding line separators. This makes
        # the bound independent of LF/CRLF and how transport splits the stream.
        self._event_bytes += len(fragment)
        if self._event_bytes > MAX_EVENT_BYTES:
            self.finish()
            raise ProtocolError("SSE event exceeds 1 MiB")
        self._line.extend(fragment)

    def finish(self) -> None:
        """Discard incomplete input at EOF; never synthesize a final event."""
        self._closed = True
        self._line.clear()
        self._data.clear()
        self._event = self._id = ""
        self._retry = None
        self._event_bytes = 0


__all__ = ["MAX_EVENT_BYTES", "SSEDecoder", "SSEEvent"]
