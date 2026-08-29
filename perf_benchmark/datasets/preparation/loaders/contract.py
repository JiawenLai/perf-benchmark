"""Host-discovered Loader Plugin contract (not a Benchmark Plugin instance)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from perf_benchmark.corpus.normalization import InputBatch


@dataclass(frozen=True, slots=True)
class LoaderContext:
    memory_bytes: int
    split: str


class LoaderHandler(Protocol):
    """One resolved Loader Plugin instance for a single load() call."""

    name: str
    version: str

    def load_local(
        self, path: Path, *, format_hint: str | None = None
    ) -> Iterator[InputBatch]:
        """Decode a local file or single-format directory into raw batches."""

    def load_remote(self, locator: str) -> Iterator[InputBatch]:
        """Acquire and decode a Hub locator into raw batches."""


__all__ = [
    "LoaderContext",
    "LoaderHandler",
]
