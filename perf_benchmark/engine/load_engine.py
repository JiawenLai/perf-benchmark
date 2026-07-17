from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import Callable

from perf_benchmark.core.events import (
    RequestCancelled,
    RequestCompleted,
    RequestFailed,
    RequestScheduled,
    RequestStarted,
)
from perf_benchmark.core.models import IndependentRequest
from perf_benchmark.core.runtime import (
    RequestOutcome,
    RequestResult,
    RequestSpec,
)
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.fixed_concurrency import FixedConcurrencyController


@dataclass(frozen=True, slots=True)
class EngineResult:
    total: int
    succeeded: int
    failed: int
    max_in_flight: int


class LoadEngine:
    def __init__(
        self,
        client,
        publisher: EventPublisher,
        *,
        id_factory: Callable[[], str] | None = None,
        fetch_max_bytes: int = 64 * 1024 * 1024,
    ) -> None:
        self.client = client
        self.publisher = publisher
        self.id_factory = id_factory or (lambda: uuid.uuid4().hex)
        self.fetch_max_bytes = fetch_max_bytes

    async def run(
        self,
        *,
        run_id: str,
        trial_id: str,
        cursor,
        controller: FixedConcurrencyController,
    ) -> EngineResult:
        tasks: set[asyncio.Task[RequestResult]] = set()
        total = succeeded = failed = 0
        max_in_flight = 0
        try:
            while tasks or not cursor.exhausted():
                capacity = controller.available_slots(len(tasks))
                if capacity and not cursor.exhausted():
                    units = cursor.fetch_units(capacity, self.fetch_max_bytes)
                    for unit in units:
                        if not isinstance(unit, IndependentRequest):
                            raise TypeError("fixed concurrency currently requires independent requests")
                        spec = self._make_spec(run_id, trial_id, unit)
                        await self.publisher.publish(
                            run_id,
                            trial_id,
                            RequestScheduled(spec.request_id, spec.source_request_id),
                        )
                        tasks.add(
                            asyncio.create_task(self._execute(run_id, trial_id, spec))
                        )
                    max_in_flight = max(max_in_flight, len(tasks))

                if not tasks:
                    if cursor.exhausted():
                        break
                    await asyncio.sleep(0)
                    continue

                done, tasks = await asyncio.wait(
                    tasks, return_when=asyncio.FIRST_COMPLETED
                )
                for task in done:
                    result = task.result()
                    total += 1
                    if result.outcome is RequestOutcome.SUCCESS:
                        succeeded += 1
                    else:
                        failed += 1
        except asyncio.CancelledError:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

        return EngineResult(
            total=total,
            succeeded=succeeded,
            failed=failed,
            max_in_flight=max_in_flight,
        )

    def _make_spec(
        self,
        run_id: str,
        trial_id: str,
        unit: IndependentRequest,
    ) -> RequestSpec:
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

    async def _execute(
        self,
        run_id: str,
        trial_id: str,
        spec: RequestSpec,
    ) -> RequestResult:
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

        if result.outcome is RequestOutcome.SUCCESS:
            payload = RequestCompleted(spec.request_id, result)
        else:
            payload = RequestFailed(spec.request_id, result)
        await self.publisher.publish(run_id, trial_id, payload)
        return result


class _NullResponseObserver:
    def on_first_output(self, offset_ns: int) -> None:
        pass

    def on_token(self, offset_ns: int) -> None:
        pass
