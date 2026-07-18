from __future__ import annotations

from perf_benchmark.core.runtime import RequestResult
from perf_benchmark.protocols.transport import AioHttpTransport


class TimedHttpClient:
    def __init__(
        self,
        *,
        timeout_s: float,
        max_connections: int,
        monotonic_ns,
    ) -> None:
        self.transport = AioHttpTransport(
            timeout_s=timeout_s,
            max_connections=max_connections,
        )
        self.monotonic_ns = monotonic_ns
        self.origin_ns = monotonic_ns()

    @property
    def session(self):
        return self.transport.session

    async def close(self) -> None:
        await self.transport.close()

    def _offset(self) -> int:
        return self.monotonic_ns() - self.origin_ns

    def _error_result(
        self,
        spec,
        outcome,
        started,
        http_status,
        error_code,
        error_message,
    ) -> RequestResult:
        return RequestResult(
            spec=spec,
            outcome=outcome,
            scheduled_offset_ns=started,
            started_offset_ns=started,
            first_output_offset_ns=None,
            completed_offset_ns=self._offset(),
            http_status=http_status,
            error_code=error_code,
            error_message=error_message[:8192],
        )
