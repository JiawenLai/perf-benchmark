from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import Enum
from typing import Protocol, runtime_checkable

from perf_benchmark.core.diagnostics import redacted_diagnostic
from perf_benchmark.core.runtime import RequestResult


class CancellationPropagationMode(str, Enum):
    STREAM_RESET = "stream-reset"
    CONNECTION_CLOSE = "connection-close"
    LOCAL_ONLY = "local-only"


@dataclass(frozen=True, slots=True)
class CancellationPropagation:
    accepted: bool
    mode: CancellationPropagationMode | None = None
    diagnostic: str | None = None

    def __post_init__(self) -> None:
        if self.diagnostic is not None:
            object.__setattr__(self, "diagnostic", redacted_diagnostic(self.diagnostic))


class RequestCancellationError(Exception):
    def __init__(self, propagation: CancellationPropagation) -> None:
        self.propagation = propagation
        super().__init__("request cancelled")


@runtime_checkable
class RuntimeAdapter(Protocol):
    async def execute(self, spec, observer: Callable[..., Awaitable[None]]) -> RequestResult:
        ...
    async def cancel(self, attempt_id: str) -> CancellationPropagation:
        ...
    async def close(self) -> None:
        ...
