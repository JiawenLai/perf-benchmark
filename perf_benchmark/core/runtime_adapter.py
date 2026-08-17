"""Stable Runtime Adapter port consumed by the fixed Load Execution Coordinator."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Protocol, runtime_checkable

from perf_benchmark.core.runtime import RequestResult


@runtime_checkable
class RuntimeAdapter(Protocol):
    """Execute one prepared RequestSpec without owning scheduler semantics."""

    async def execute(self, spec, observer: Callable[..., Awaitable[None]]) -> RequestResult:
        """Send one request and return the canonical result."""

    async def close(self) -> None:
        """Release adapter-owned transport resources."""

