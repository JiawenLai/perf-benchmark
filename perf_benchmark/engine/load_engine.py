from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from typing import Callable

from perf_benchmark.core.events import (
    RequestCancelled,
    RequestCompleted,
    RequestFailed,
    RequestScheduled,
    RequestStarted,
)
from perf_benchmark.core.models import IndependentRequest
from perf_benchmark.core.runtime import RequestOutcome, RequestResult, RequestSpec
from perf_benchmark.engine.arrival import HistoricalReplayController, RequestRateController
from perf_benchmark.engine.clock import SystemClock
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.fixed_concurrency import FixedConcurrencyController


@dataclass(frozen=True, slots=True)
class EngineResult:
    total: int
    succeeded: int
    failed: int
    max_in_flight: int
    unmet_permits: int = 0
    max_dispatch_lag_ns: int = 0


@dataclass(slots=True)
class _RunState:
    tasks: set[asyncio.Task[RequestResult]] = field(default_factory=set)
    total: int = 0
    succeeded: int = 0
    failed: int = 0
    max_in_flight: int = 0
    max_dispatch_lag_ns: int = 0


class LoadEngine:
    def __init__(
        self,
        client,
        publisher: EventPublisher,
        *,
        id_factory: Callable[[], str] | None = None,
        fetch_max_bytes: int = 64 * 1024 * 1024,
        clock=None,
    ) -> None:
        self.client = client
        self.publisher = publisher
        self.id_factory = id_factory or (lambda: uuid.uuid4().hex)
        self.fetch_max_bytes = fetch_max_bytes
        self.clock = clock or SystemClock()

    async def run(self, *, run_id: str, trial_id: str, cursor, controller) -> EngineResult:
        state = _RunState()
        try:
            if isinstance(controller, FixedConcurrencyController):
                await self._run_fixed(run_id, trial_id, cursor, controller, state)
                unmet = 0
            elif isinstance(controller, RequestRateController):
                await self._run_rate(run_id, trial_id, cursor, controller, state)
                unmet = controller.unmet_permits
            elif isinstance(controller, HistoricalReplayController):
                await self._run_historical(run_id, trial_id, cursor, controller, state)
                unmet = 0
            else:
                raise TypeError(f"unsupported workload controller: {type(controller)!r}")
            await self._drain(state)
        except asyncio.CancelledError:
            await self._cancel_all(state)
            raise

        return EngineResult(
            total=state.total,
            succeeded=state.succeeded,
            failed=state.failed,
            max_in_flight=state.max_in_flight,
            unmet_permits=unmet,
            max_dispatch_lag_ns=state.max_dispatch_lag_ns,
        )

    async def _run_fixed(self, run_id, trial_id, cursor, controller, state) -> None:
        while state.tasks or not cursor.exhausted():
            await self._reap_ready(state)
            capacity = controller.available_slots(len(state.tasks))
            if capacity and not cursor.exhausted():
                for unit in cursor.fetch_units(capacity, self.fetch_max_bytes):
                    await self._dispatch(run_id, trial_id, unit, state)
            if state.tasks:
                await self._reap_one(state)
            elif not cursor.exhausted():
                await asyncio.sleep(0)

    async def _run_rate(self, run_id, trial_id, cursor, controller, state) -> None:
        origin_ns = self.clock.monotonic_ns()
        pending = self._fetch_one(cursor)
        while pending is not None:
            due_offset = controller.next_due_ns()
            if controller.duration_ns is not None and due_offset > controller.duration_ns:
                break
            due_ns = origin_ns + due_offset
            await self._wait_until_or_completion(state, due_ns)
            await self._reap_ready(state)
            if len(state.tasks) < controller.max_in_flight:
                await self._dispatch(run_id, trial_id, pending, state)
                pending = self._fetch_one(cursor)
            else:
                controller.unmet_permits += 1

    async def _run_historical(self, run_id, trial_id, cursor, controller, state) -> None:
        origin_ns = self.clock.monotonic_ns()
        pending = self._fetch_one(cursor)
        while pending is not None:
            due_ns = origin_ns + controller.due_offset_ns(pending)
            while len(state.tasks) >= controller.max_in_flight:
                await self._reap_one(state)
            await self._wait_until_or_completion(state, due_ns)
            await self._reap_ready(state)
            now = self.clock.monotonic_ns()
            state.max_dispatch_lag_ns = max(
                state.max_dispatch_lag_ns, max(0, now - due_ns)
            )
            await self._dispatch(run_id, trial_id, pending, state)
            pending = self._fetch_one(cursor)

    async def _dispatch(self, run_id, trial_id, unit, state) -> None:
        if not isinstance(unit, IndependentRequest):
            raise TypeError("current controllers require independent requests")
        spec = self._make_spec(run_id, trial_id, unit)
        await self.publisher.publish(
            run_id,
            trial_id,
            RequestScheduled(spec.request_id, spec.source_request_id),
        )
        state.tasks.add(asyncio.create_task(self._execute(run_id, trial_id, spec)))
        state.max_in_flight = max(state.max_in_flight, len(state.tasks))

    def _fetch_one(self, cursor):
        if cursor.exhausted():
            return None
        units = cursor.fetch_units(1, self.fetch_max_bytes)
        return units[0] if units else None

    async def _wait_until_or_completion(self, state: _RunState, due_ns: int) -> None:
        while self.clock.monotonic_ns() < due_ns:
            timer = asyncio.create_task(self.clock.sleep_until(due_ns))
            waiters = set(state.tasks)
            waiters.add(timer)
            done, _ = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
            if timer not in done:
                timer.cancel()
                await asyncio.gather(timer, return_exceptions=True)
            await self._reap_ready(state)

    async def _reap_ready(self, state: _RunState) -> None:
        done = {task for task in state.tasks if task.done()}
        if done:
            self._consume_done(state, done)

    async def _reap_one(self, state: _RunState) -> None:
        if not state.tasks:
            return
        done, _ = await asyncio.wait(state.tasks, return_when=asyncio.FIRST_COMPLETED)
        self._consume_done(state, done)

    def _consume_done(self, state: _RunState, done) -> None:
        state.tasks.difference_update(done)
        for task in done:
            result = task.result()
            state.total += 1
            if result.outcome is RequestOutcome.SUCCESS:
                state.succeeded += 1
            else:
                state.failed += 1

    async def _drain(self, state: _RunState) -> None:
        while state.tasks:
            await self._reap_one(state)

    async def _cancel_all(self, state: _RunState) -> None:
        for task in state.tasks:
            task.cancel()
        await asyncio.gather(*state.tasks, return_exceptions=True)
        state.tasks.clear()

    def _make_spec(self, run_id, trial_id, unit: IndependentRequest) -> RequestSpec:
        return RequestSpec(
            run_id=run_id,
            trial_id=trial_id,
            request_id=self.id_factory(),
            attempt_id=self.id_factory(),
            source_request_id=unit.request.source_request_id,
            session_id=None,
            turn_id=None,
            input=unit.request.input,
            max_output_tokens=unit.request.max_output_tokens,
        )

    async def _execute(self, run_id, trial_id, spec: RequestSpec) -> RequestResult:
        await self.publisher.publish(run_id, trial_id, RequestStarted(spec.request_id))
        try:
            result = await self.client.execute(spec, _NullResponseObserver())
        except asyncio.CancelledError:
            await self.publisher.publish(run_id, trial_id, RequestCancelled(spec.request_id))
            raise
        except Exception as error:
            result = RequestResult(
                spec=spec,
                outcome=RequestOutcome.CLIENT_ERROR,
                scheduled_offset_ns=0,
                started_offset_ns=0,
                first_output_offset_ns=None,
                completed_offset_ns=0,
                error_code=type(error).__name__,
                error_message=str(error),
            )
        payload = (
            RequestCompleted(spec.request_id, result)
            if result.outcome is RequestOutcome.SUCCESS
            else RequestFailed(spec.request_id, result)
        )
        await self.publisher.publish(run_id, trial_id, payload)
        return result


class _NullResponseObserver:
    def on_first_output(self, offset_ns: int) -> None:
        pass

    def on_token(self, offset_ns: int) -> None:
        pass
