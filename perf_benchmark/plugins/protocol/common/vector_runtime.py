"""Shared non-streaming vector response decoder (packaging helper, not a Plugin)."""

from collections.abc import Mapping
from typing import Any

import ijson

from perf_benchmark.core.runtime import (
    ResponseCompleted,
    ResponseFirstOutput,
    UsageReceived,
)
from perf_benchmark.protocols.http import ProtocolDecodeError


class UsageOnlyJsonDecoder:
    retained_bytes = 0

    def __init__(self, **_ignored) -> None:
        self._items = ijson.sendable_list()
        self._parser = ijson.items_coro(self._items, "usage")
        self._usage: Mapping[str, Any] | None = None
        self._finished = False

    def feed(self, data: bytes) -> None:
        if self._finished:
            raise ProtocolDecodeError("response already completed")
        try:
            self._parser.send(data)
        except (ijson.JSONError, ValueError) as error:
            raise ProtocolDecodeError(f"invalid JSON response: {error}") from error
        if self._items:
            item = self._items[-1]
            if isinstance(item, Mapping):
                self._usage = item
            self._items.clear()

    def finish(self) -> int | None:
        if self._finished:
            raise ProtocolDecodeError("response already completed")
        try:
            self._parser.close()
        except (ijson.JSONError, ValueError) as error:
            raise ProtocolDecodeError(f"invalid JSON response: {error}") from error
        self._finished = True
        usage = self._usage or {}
        return int(usage["prompt_tokens"]) if usage.get("prompt_tokens") is not None else None


class VectorDecoder(UsageOnlyJsonDecoder):
    def feed(self, chunk):
        super().feed(chunk.data)
        return []

    def finish(self, offset_ns: int):
        prompt_tokens = super().finish()
        return [
            ResponseFirstOutput(offset_ns),
            UsageReceived(prompt_tokens or 0, 0, 0, offset_ns),
            ResponseCompleted(offset_ns),
        ]
