import asyncio
from contextlib import asynccontextmanager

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
            turns=[Turn(
                id=f"{prefix}-t{index}",
                request_payload_ref=PayloadRef(
                    f"request:{index}:1", "chat.messages-json-seq.v1", 1
                ),
            )],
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
