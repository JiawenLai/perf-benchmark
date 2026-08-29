from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from perf_benchmark.core.events import RequestCancelled, RequestScheduled, RequestStarted
from perf_benchmark.core.diagnostics import redacted_error
from perf_benchmark.core.models import RequestTemplate
from perf_benchmark.core.runtime import (
    RequestLifecycle,
    RequestLifecycleState,
    RequestOutcome,
    RequestResult,
    RequestSpec,
)
from perf_benchmark.core.runtime_adapter import RuntimeAdapter
from perf_benchmark.engine.support.observers import build_response_observer
from perf_benchmark.engine.policies.cancellation import (
    AttemptCancellation,
    AttemptCancellationContext,
    run_cancellable_attempt,
)


class AttemptLifecycle:
    def __init__(
        self,
        client: RuntimeAdapter,
        publisher,
        *,
        id_factory: Callable[[], str],
        lifecycle_observer=None,
        response_observers=None,
        clock=None,
        publish_result: Callable[..., Awaitable[None]],
    ) -> None:
        self.client = client
        self.publisher = publisher
        self.id_factory = id_factory
        self.lifecycle_observer = lifecycle_observer
        self.response_observers = response_observers
        self.clock = clock
        self._publish_result = publish_result
        self._logical_request_ordinals: dict[str, int] = {}
        self._next_logical_request_ordinal = 0

    def make_spec(
        self,
        run_id: str,
        trial_id: str,
        request: RequestTemplate,
        request_input,
        session_id: str | None = None,
        turn_id: str | None = None,
        request_id: str | None = None,
        attempt_ordinal: int = 0,
        logical_request_ordinal: int | None = None,
    ) -> RequestSpec:
        resolved_request_id = request_id or self.id_factory()
        if logical_request_ordinal is None:
            logical_request_ordinal = self._logical_request_ordinals.get(resolved_request_id)
        if logical_request_ordinal is None:
            logical_request_ordinal = self._next_logical_request_ordinal
            self._next_logical_request_ordinal += 1
            self._logical_request_ordinals[resolved_request_id] = logical_request_ordinal
        return RequestSpec(
            run_id,
            trial_id,
            resolved_request_id,
            self.id_factory(),
            request.source_request_id,
            session_id,
            turn_id,
            request_input,
            request.max_output_tokens,
            self.publisher.monotonic_ns() - self.publisher.origin_ns,
            self.publisher.origin_ns,
            request.metadata,
            attempt_ordinal,
            logical_request_ordinal,
        )

    def make_lifecycle(self, request_id: str) -> RequestLifecycle:
        lifecycle = RequestLifecycle(request_id, self.lifecycle_observer)
        for state in (
            RequestLifecycleState.READY,
            RequestLifecycleState.ADMISSION_PENDING,
            RequestLifecycleState.ADMITTED,
        ):
            lifecycle.transition(state)
        return lifecycle

    async def start(
        self,
        run_id: str,
        trial_id: str,
        spec: RequestSpec,
        lifecycle: RequestLifecycle | None = None,
        *,
        publish_result: bool = True,
        cancellation: AttemptCancellationContext | None = None,
    ) -> asyncio.Task:
        if lifecycle is None:
            lifecycle = self.make_lifecycle(spec.request_id)
        lifecycle.transition(RequestLifecycleState.SCHEDULED)
        await self.publisher.publish(
            run_id, trial_id, RequestScheduled(spec.request_id, spec.source_request_id)
        )
        task = asyncio.create_task(
            self.execute(
                run_id,
                trial_id,
                spec,
                lifecycle,
                publish_result=publish_result,
                cancellation=cancellation,
            )
        )
        task.add_done_callback(lambda item: lifecycle.transition(
            RequestLifecycleState.CANCELLED if item.cancelled() else RequestLifecycleState.FAILED
        ) if lifecycle.state not in {
            RequestLifecycleState.REJECTED, RequestLifecycleState.SUCCEEDED,
            RequestLifecycleState.FAILED, RequestLifecycleState.TIMED_OUT,
            RequestLifecycleState.CANCELLED,
        } else None)
        return task

    async def publish_cancelled(
        self, run_id: str, trial_id: str, spec: RequestSpec, lifecycle: RequestLifecycle
    ) -> None:
        lifecycle.transition(RequestLifecycleState.CANCELLED)
        completed_ns = self.publisher.monotonic_ns() - self.publisher.origin_ns
        result = RequestResult(
            spec,
            RequestOutcome.CANCELLED,
            spec.scheduled_offset_ns,
            spec.scheduled_offset_ns,
            None,
            completed_ns,
        )
        await self.publisher.publish(run_id, trial_id, RequestCancelled(spec.request_id, result))

    async def execute(
        self,
        run_id: str,
        trial_id: str,
        spec: RequestSpec,
        lifecycle: RequestLifecycle,
        *,
        publish_result: bool = True,
        cancellation: AttemptCancellationContext | None = None,
    ) -> RequestResult:
        lifecycle.transition(RequestLifecycleState.IN_FLIGHT)
        started = self.publisher.monotonic_ns() - self.publisher.origin_ns
        try:
            await self.publisher.publish(run_id, trial_id, RequestStarted(spec.request_id))
        except BaseException:
            await self.publish_cancelled(run_id, trial_id, spec, lifecycle)
            raise
        cancellation_state = (
            None if cancellation is None else AttemptCancellation(cancellation)
        )
        observer = build_response_observer(
            self.publisher,
            run_id,
            trial_id,
            spec.request_id,
            on_streaming=lambda: lifecycle.transition(RequestLifecycleState.STREAMING)
            if lifecycle.state is RequestLifecycleState.IN_FLIGHT else None,
            on_output_chunk=None
            if cancellation_state is None
            else cancellation_state.observe_output_chunk,
            on_transport_handoff=None
            if cancellation_state is None
            else lambda: cancellation_state.start(
                self.clock.monotonic_ns(),
                self.publisher.monotonic_ns() - self.publisher.origin_ns,
            ),
            plugins=self.response_observers,
        )
        try:
            try:
                result = await run_cancellable_attempt(
                    self.client, spec, observer, cancellation_state, self.clock,
                    self.publisher, started,
                )
            except Exception as error:
                result = RequestResult(
                    spec,
                    RequestOutcome.CLIENT_ERROR,
                    0,
                    0,
                    None,
                    0,
                    error_code=type(error).__name__,
                    error_message=redacted_error(error),
                )
        except asyncio.CancelledError:
            await observer.cancel()
            result = RequestResult(
                spec,
                RequestOutcome.CANCELLED,
                spec.scheduled_offset_ns,
                started,
                None,
                self.publisher.monotonic_ns() - self.publisher.origin_ns,
            )
            lifecycle.transition(RequestLifecycleState.CANCELLED)
            if publish_result:
                await self._publish_result(run_id, trial_id, result)
            return result
        except BaseException:
            await observer.cancel()
            await self.publish_cancelled(run_id, trial_id, spec, lifecycle)
            raise
        observer_error = None
        try:
            await observer.finish()
        except BaseException as error:
            observer_error = error
            await observer.cancel()
        if observer_error is not None and not publish_result:
            await self.publish_cancelled(run_id, trial_id, spec, lifecycle)
            raise observer_error
        terminal_state = {
            RequestOutcome.SUCCESS: RequestLifecycleState.SUCCEEDED,
            RequestOutcome.TIMEOUT: RequestLifecycleState.TIMED_OUT,
            RequestOutcome.CANCELLED: RequestLifecycleState.CANCELLED,
        }.get(result.outcome, RequestLifecycleState.FAILED)
        if lifecycle.state is not terminal_state:
            lifecycle.transition(terminal_state)
        if publish_result:
            await self._publish_result(run_id, trial_id, result)
        if observer_error is not None:
            raise observer_error
        return result
