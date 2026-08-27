"""Host-discovered Loader Plugin contract (not a Benchmark Activation)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from perf_benchmark.datasets.preparation.profile_contract import ProfileInputBatch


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
    ) -> Iterator[ProfileInputBatch]:
        """Decode a local file or single-format directory into raw batches."""

    def load_remote(self, locator: str) -> Iterator[ProfileInputBatch]:
        """Acquire and decode a Hub locator into raw batches."""


@dataclass(frozen=True, slots=True)
class LoaderDefinition:
    """Installable Loader Plugin identity and match claims."""

    name: str
    version: str
    suffixes: frozenset[str]
    schemes: frozenset[str]
    unprefixed_hub: bool
    factory: Callable[[LoaderContext], LoaderHandler]

    def __post_init__(self) -> None:
        if not self.name or not self.version:
            raise ValueError("Loader Plugin identity must not be empty")
        if self.suffixes and any(not item.startswith(".") for item in self.suffixes):
            raise ValueError("Loader suffixes must include the leading dot")
        if not self.suffixes and not self.schemes and not self.unprefixed_hub:
            raise ValueError("Loader Plugin must claim suffixes and/or Hub schemes")
        if not callable(self.factory):
            raise TypeError("Loader Plugin factory must be callable")


LOADER_ENTRY_POINT_GROUP = "perf_benchmark.dataset_loaders"

__all__ = [
    "LOADER_ENTRY_POINT_GROUP",
    "LoaderContext",
    "LoaderDefinition",
    "LoaderHandler",
]
