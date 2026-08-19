"""Stable Runtime Adapter port consumed by the fixed Load Execution Coordinator."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import Enum
from typing import Protocol, runtime_checkable

from perf_benchmark.core.runtime import RequestResult


class CancellationPropagationMode(str, Enum):
    """How an Attempt cancellation was propagated to the upstream transport."""

    STREAM_RESET = "stream-reset"
    CONNECTION_CLOSE = "connection-close"
    LOCAL_ONLY = "local-only"


@dataclass(frozen=True, slots=True)
class CancellationPropagation:
    """Payload-free result of one request-scoped cancellation operation."""

    accepted: bool
    mode: CancellationPropagationMode | None = None
    diagnostic: str | None = None


class RequestCancellationError(Exception):
    """Internal signal preserving request cancellation across a response context."""

    def __init__(self, propagation: CancellationPropagation) -> None:
        self.propagation = propagation
        super().__init__("request cancelled")


@runtime_checkable
class RuntimeAdapter(Protocol):
    """Execute one prepared RequestSpec without owning scheduler semantics."""

    async def execute(self, spec, observer: Callable[..., Awaitable[None]]) -> RequestResult:
        """Send one request and return the canonical result."""

    async def cancel(self, attempt_id: str) -> CancellationPropagation:
        """Cancel only the active Attempt identified by ``attempt_id``."""

    async def close(self) -> None:
        """Release adapter-owned transport resources."""
