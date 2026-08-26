import asyncio
import time
from dataclasses import replace
from perf_benchmark.core.runtime import RequestOutcome, RequestResult
from perf_benchmark.protocols.http import (
    ProtocolDecodeError,
    apply_request_middlewares,
    build_request_middlewares,
)
from perf_benchmark.protocols.api_keys import ApiKeySelector
from perf_benchmark.protocols.transport import AioHttpTransport
from perf_benchmark.core.runtime_adapter import CancellationPropagation


class TimedHttpClient:
    supports_transport_handoff = True

    def __init__(
        self,
        target,
        *,
        timeout_s: float = 6 * 60 * 60,
        max_connections: int = 0,
        monotonic_ns=time.monotonic_ns,
        middlewares=None,
        api_key_selector: ApiKeySelector | None = None,
    ) -> None:
        self.encoder = self.encoder_type()
        self.target = target
        self.middlewares = (
            build_request_middlewares(
                target, timeout_s, api_key_selector=api_key_selector
            )
            if middlewares is None
            else tuple(middlewares)
        )
        self.transport = AioHttpTransport(max_connections=max_connections)
        self.monotonic_ns = monotonic_ns
        self.origin_ns = monotonic_ns()

    @property
    def session(self):
        return self.transport.session

    async def close(self) -> None:
        await self.transport.close()

    async def cancel(self, attempt_id: str) -> CancellationPropagation:
        """Cancel only the active Attempt and preserve the shared HTTP session."""

        return await self.transport.cancel(attempt_id)

    def mark_completed(self, attempt_id: str) -> None:
        """Stop cancellation races once protocol decoding observes completion."""

        self.transport.mark_completed(attempt_id)

    def _offset(self, origin_ns: int | None = None) -> int:
        return self.monotonic_ns() - (self.origin_ns if origin_ns is None else origin_ns)

    def _prepare_request(self, request, spec):
        trace_body = spec.metadata.get("trace_body_overrides")
        if trace_body:
            if request.json_body is None:
                raise ValueError("production trace body overrides require a JSON protocol")
            request = replace(request, json_body={**request.json_body, **dict(trace_body)})
        trace_model = spec.metadata.get("trace_model")
        if trace_model and request.json_body is not None:
            request = replace(request, json_body={**request.json_body, "model": trace_model})
        return apply_request_middlewares(request, spec, self.middlewares)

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
            scheduled_offset_ns=spec.scheduled_offset_ns,
            started_offset_ns=started,
            first_output_offset_ns=None,
            completed_offset_ns=self._offset(spec.monotonic_origin_ns),
            http_status=http_status,
            error_code=error_code,
            error_message=error_message[:8192],
        )

    async def _http_error_result(self, spec, started, response):
        if response.status == 200:
            return None
        body = (
            "[response body redacted by trace-envelope-v1]"
            if spec.metadata.get("trace_redaction_policy")
            else "[response body redacted]"
        )
        return self._error_result(
            spec,
            RequestOutcome.HTTP_ERROR,
            started,
            response.status,
            f"http_{response.status}",
            f"{response.reason} {body}".strip(),
        )

    def connector_diagnostics(self) -> dict[str, object]:
        return self.transport.diagnostics()

    def reset_connector_diagnostics(self) -> None:
        self.transport.reset_diagnostics()

    def _exception_result(self, spec, started, http_status, error):
        if isinstance(error, asyncio.TimeoutError):
            outcome, code, message = (
                RequestOutcome.TIMEOUT,
                "timeout",
                str(error) or "request timed out",
            )
        elif isinstance(error, ProtocolDecodeError):
            outcome, code, message = RequestOutcome.PROTOCOL_ERROR, "protocol_error", str(error)
        else:
            outcome, code, message = RequestOutcome.CLIENT_ERROR, type(error).__name__, str(error)
        return self._error_result(spec, outcome, started, http_status, code, message)
