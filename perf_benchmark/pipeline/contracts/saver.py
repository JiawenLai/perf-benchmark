"""Saver Stage backend contract and immutable persistence records."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from perf_benchmark.pipeline.context import SaverContext

from perf_benchmark.pipeline.contracts.results import ResultReader, ResultRecord, RunRecord, ResultCommit


@dataclass(frozen=True, slots=True)
class SaverArtifact:
    kind: str
    location: str


class SaverBackend(Protocol):
    @property
    def artifact(self) -> SaverArtifact: ...
    def open(self) -> None: ...
    def write_batch(self, records: Sequence[ResultRecord]) -> ResultCommit | None: ...
    def finalize(self, run: RunRecord) -> ResultReader: ...
    def close(self) -> None: ...


class SaverPlugin(Protocol):
    def open_reader(self, location: str) -> ResultReader: ...
    def create_backend(self, run: RunRecord, ctx: SaverContext) -> SaverBackend: ...


class BodyStoreHandle(Protocol):
    endpoint: str
    gateway_endpoint: str
    gateway_grace_seconds: float

    async def stop_intake(self) -> None: ...
    async def verdicts(self, limit: int) -> list[dict]: ...
    async def acknowledge(self, ids: list[str]) -> None: ...
    async def pending(self) -> int: ...
    async def diagnostics(self) -> dict: ...
    async def close(self) -> None: ...


@runtime_checkable
class BodyStoreSaver(Protocol):
    @property
    def body_store_enabled(self) -> bool: ...
    async def open_body_store(self, run_id: str, base_dir: Path) -> BodyStoreHandle: ...
