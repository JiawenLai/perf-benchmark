import asyncio
from contextlib import asynccontextmanager

import pytest

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.pipeline.contracts import TrialExecution
from perf_benchmark.pipeline.payloads import PayloadRef
from perf_benchmark.plugins.scheduler.closed_loop import (
    ClosedLoopScheduler,
)


async def _sessions(count, prefix="s"):
    for index in range(count):
        yield Session(
            id=f"{prefix}{index}",
            turns=[
                Turn(
                    id=f"{prefix}-t{index}",
                    request_payload_ref=PayloadRef(index, 1),
                )
            ],
        )


async def test_closed_loop_opens_one_trial_and_bounds_admission(
    stage_context,
) -> None:
    active = maximum = 0
    completed = []
    specs = []

    class Runner:
        async def run(self, session):
            nonlocal active, maximum
            active += 1
            maximum = max(maximum, active)
            await asyncio.sleep(0.01)
            active -= 1
            completed.append(session.id)

        async def cancel(self, session, reason):
            completed.append((session.id, reason))

    class Trials:
        @asynccontextmanager
        async def open(self, spec):
            specs.append(spec)
            trial = Trial(
                id="trial",
                name=spec.name,
                parameters=dict(spec.parameters),
            )
            yield TrialExecution(
                trial,
                _sessions(5),
                Runner(),
            )

    run = Run(name="scheduler")
    ctx = stage_context(
        "scheduler",
        {"concurrency": 2},
        run,
    )
    await ClosedLoopScheduler().schedule(Trials(), ctx)

    assert maximum == 2
    assert completed == ["s0", "s1", "s2", "s3", "s4"]
    assert len(specs) == 1
    assert specs[0].parameters == {"concurrency": 2}


async def test_closed_loop_waits_when_ready_input_is_delayed(stage_context) -> None:
    release = asyncio.Event()
    first_completed = asyncio.Event()
    completed = []

    async def starving_sessions():
        yield Session(id="s0", turns=[Turn(id="t0", request_payload_ref=PayloadRef(0, 1))])
        await release.wait()
        yield Session(id="s1", turns=[Turn(id="t1", request_payload_ref=PayloadRef(1, 1))])

    class Runner:
        async def run(self, session):
            completed.append(session.id)
            if session.id == "s0":
                first_completed.set()

        async def cancel(self, session, reason):
            pass

    class Trials:
        @asynccontextmanager
        async def open(self, spec):
            yield TrialExecution(
                Trial(id="trial", parameters=dict(spec.parameters)),
                starving_sessions(),
                Runner(),
            )

    ctx = stage_context("scheduler", {"concurrency": 1}, Run(name="scheduler"))
    scheduled = asyncio.create_task(ClosedLoopScheduler().schedule(Trials(), ctx))
    await asyncio.wait_for(first_completed.wait(), timeout=1)
    await asyncio.sleep(0)
    assert not scheduled.done()
    release.set()
    await scheduled
    assert completed == ["s0", "s1"]


async def test_worker_failure_does_not_block_on_full_ready_queue(stage_context):
    class Runner:
        async def run(self, session):
            await asyncio.sleep(0)
            raise RuntimeError("writer failed")

    class Trials:
        @asynccontextmanager
        async def open(self, spec):
            yield TrialExecution(Trial(id="trial"), _sessions(100), Runner())

    ctx = stage_context("scheduler", {"concurrency": 1}, Run(name="scheduler"))
    with pytest.raises(RuntimeError, match="writer failed"):
        await asyncio.wait_for(ClosedLoopScheduler().schedule(Trials(), ctx), timeout=1)
