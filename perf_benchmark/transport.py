from contextlib import ExitStack, asynccontextmanager
from collections import Counter
from dataclasses import dataclass
from functools import partial
import asyncio
import io
import time
from collections.abc import Callable
from collections import Counter
import aiohttp
from perf_benchmark.protocols.http import HttpRequest
from perf_benchmark.core.diagnostics import redacted_error
from perf_benchmark.core.runtime_adapter import (
    CancellationPropagation,
    CancellationPropagationMode,
    RequestCancellationError,
)


_STATS = (
    "max_acquired", "max_idle", "max_waiters", "owned_sockets_high_water",
    "connections_created", "connections_reused", "request_exceptions", "connection_errors",
    "connection_acquisition_wait_ns", "connection_acquisition_wait_total_ns",
    "connection_acquisition_wait_count",
)


class AioHttpTransport:
    def __init__(self, *, max_connections: int = 0) -> None:
        self.max_connections = max_connections
        self.session: aiohttp.ClientSession | None = None
        self._stats = dict.fromkeys(_STATS, 0)
        self._api_key_slot_counts: Counter[int] = Counter()
        self._active: dict[str, _ActiveRequest] = {}

    def _trace_config(self) -> aiohttp.TraceConfig:
        trace = aiohttp.TraceConfig()

        async def queued_start(_session, context, _params):
            context.queued_at_ns = time.perf_counter_ns()
            self._sample_connector()

        async def queued_end(_session, context, _params):
            started = getattr(context, "queued_at_ns", None)
            if started is not None:
                waited_ns = time.perf_counter_ns() - started
                self._stats["connection_acquisition_wait_total_ns"] += waited_ns
                self._stats["connection_acquisition_wait_ns"] = max(
                    self._stats["connection_acquisition_wait_ns"], waited_ns
                )
                self._stats["connection_acquisition_wait_count"] += 1
            self._sample_connector()

        async def request_exception(_session, _context, params):
            self._stats["request_exceptions"] += 1
            if isinstance(params.exception, (aiohttp.ClientConnectionError, OSError)):
                self._stats["connection_errors"] += 1
            self._sample_connector()

        async def request_start(_session, context, _params):
            trace_context = getattr(context, "trace_request_ctx", None)
            slot = None if trace_context is None else trace_context.get("api_key_slot")
            if slot is not None:
                self._api_key_slot_counts[int(slot)] += 1

        async def increment(name, *_args):
            self._stats[name] += 1
            self._sample_connector()

        trace.on_connection_queued_start.append(queued_start)
        trace.on_connection_queued_end.append(queued_end)
        trace.on_request_exception.append(request_exception)
        trace.on_request_start.append(request_start)
        trace.on_connection_create_end.append(partial(increment, "connections_created"))
        trace.on_connection_reuseconn.append(partial(increment, "connections_reused"))
        return trace

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(limit=self.max_connections, ttl_dns_cache=300),
                trust_env=True,
                trace_configs=[self._trace_config()],
            )
        return self.session

    def _sample_connector(self) -> None:
        connector = None if self.session is None else self.session.connector
        if connector is None:
            return
        acquired, idle, waiters = (
            len(connector._acquired),
            sum(map(len, connector._conns.values())),
            sum(map(len, connector._waiters.values())),
        )
        for name, value in zip(
            _STATS,
            (acquired, idle, waiters, acquired + idle),
        ):
            self._stats[name] = max(self._stats[name], value)

    def diagnostics(self) -> dict[str, object]:
        self._sample_connector()
        limit = self.max_connections or None
        result = {
            **{name: self._stats[name] for name in _STATS[:8]},
            "connection_limit": limit,
            "connector_utilization": (
                self._stats["max_acquired"] / limit if limit is not None else None
            ),
            "connection_acquisition_wait_ms": self._stats["connection_acquisition_wait_ns"] / 1e6,
            "connection_acquisition_wait_total_ms": self._stats["connection_acquisition_wait_total_ns"] / 1e6,
            "connection_acquisition_wait_count": self._stats["connection_acquisition_wait_count"],
        }
        if self._api_key_slot_counts:
            result["api_key_slots"] = {
                str(slot): self._api_key_slot_counts[slot]
                for slot in sorted(self._api_key_slot_counts)
            }
        return result

    def reset_diagnostics(self) -> None:
        self._stats = dict.fromkeys(_STATS, 0)
        self._api_key_slot_counts.clear()
        self._sample_connector()

    @asynccontextmanager
    async def send(
        self, request: HttpRequest, *, attempt_id: str,
        on_handoff: Callable[[], None] | None = None,
    ):
        if request.timeout_s is None:
            raise ValueError("request timeout middleware was not applied")
        session = await self._ensure_session()
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("HTTP request execution requires an asyncio Task")
        active = _ActiveRequest(task)
        if attempt_id in self._active:
            raise ValueError(f"attempt already active: {attempt_id}")
        self._active[attempt_id] = active
        self._sample_connector()
        try:
            if on_handoff is not None:
                on_handoff()
            with ExitStack() as files:
                kwargs = {"json": request.json_body}
                if request.multipart_body is not None:
                    form = aiohttp.FormData()
                    for name, value in request.multipart_body.fields.items():
                        form.add_field(name, value)
                    for item in request.multipart_body.files:
                        content = (
                            files.enter_context(item.path.open("rb"))
                            if item.path is not None
                            else io.BytesIO(item.data)
                        )
                        form.add_field(
                            item.field_name,
                            content,
                            filename=item.filename,
                            content_type=item.content_type,
                        )
                    kwargs = {"data": form}
                if request.api_key_slot is not None:
                    self._api_key_slot_counts[request.api_key_slot] += 1
                async with session.post(
                    request.url,
                    headers=request.headers,
                    timeout=aiohttp.ClientTimeout(total=request.timeout_s),
                    trace_request_ctx={
                        "api_key_slot": getattr(request, "api_key_slot", None)
                    },
                    **kwargs,
                ) as response:
                    active.response = response
                    self._sample_connector()
                    yield response
                self._sample_connector()
        except asyncio.CancelledError:
            if active.cancellation is not None:
                raise RequestCancellationError(active.cancellation) from None
            raise
        finally:
            if self._active.get(attempt_id) is active:
                del self._active[attempt_id]

    def mark_completed(self, attempt_id: str) -> None:
        """Remove a protocol-complete Attempt from the cancellable set."""

        self._active.pop(attempt_id, None)

    async def cancel(self, attempt_id: str) -> CancellationPropagation:
        """Close one active HTTP response and interrupt only its execution task."""

        active = self._active.get(attempt_id)
        if active is None or active.task.done():
            return CancellationPropagation(accepted=False)
        if active.cancellation is not None:
            return active.cancellation
        # Let a response handoff scheduled in the same event-loop turn publish its
        # response before deciding whether connection-level propagation is possible.
        if active.response is None:
            await asyncio.sleep(0)
            active = self._active.get(attempt_id)
            if active is None or active.task.done():
                return CancellationPropagation(accepted=False)
            if active.cancellation is not None:
                return active.cancellation

        mode = CancellationPropagationMode.LOCAL_ONLY
        diagnostic = None
        if active.response is not None:
            try:
                # aiohttp currently speaks HTTP/1.1; closing this response discards
                # only its connection while keeping the shared ClientSession alive.
                active.response.close()
                mode = CancellationPropagationMode.CONNECTION_CLOSE
            except Exception as error:
                diagnostic = redacted_error(error)
        active.cancellation = CancellationPropagation(
            accepted=True,
            mode=mode,
            diagnostic=diagnostic,
        )
        active.task.cancel()
        return active.cancellation

    async def close(self) -> None:
        if self.session is not None and not self.session.closed:
            await self.session.close()


@dataclass(slots=True)
class _ActiveRequest:
    task: asyncio.Task
    response: aiohttp.ClientResponse | None = None
    cancellation: CancellationPropagation | None = None
