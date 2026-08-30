import asyncio

from perf_benchmark.core.models import Run, Session, Turn
from perf_benchmark.plugins.builtin.scheduler.closed_loop import (
    ClosedLoopScheduler,
)


async def _sessions(count):
    for index in range(count):
        yield Session(
            id=f"s{index}",
            turns=[Turn(
                id=f"t{index}",
                request_messages=[
                    {"role": "user", "content": "q"}
                ],
            )],
        )


async def test_scheduler_only_controls_bounded_admission(
    stage_context,
) -> None:
    active = maximum = 0
    completed = []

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

    run = Run(name="scheduler")
    ctx = stage_context(
        "scheduler", {"concurrency": 2}, run
    )
    await ClosedLoopScheduler().schedule(
        _sessions(5), Runner(), ctx
    )

    assert maximum == 2
    assert completed == ["s0", "s1", "s2", "s3", "s4"]
    assert ctx.run.trial.measurements["target_concurrency"] == 2


async def test_scheduler_cancels_already_admitted_sessions(
    stage_context,
) -> None:
    started = asyncio.Event()
    cancelled = []

    class Runner:
        async def run(self, session):
            started.set()
            await asyncio.sleep(0.02)

        async def cancel(self, session, reason):
            cancelled.append((session.id, reason))

    run = Run(name="scheduler")
    ctx = stage_context(
        "scheduler", {"concurrency": 1}, run
    )
    task = asyncio.create_task(
        ClosedLoopScheduler().schedule(
            _sessions(5), Runner(), ctx
        )
    )
    await started.wait()
    ctx.run.cancellation.cancel("stop")
    await task

    assert cancelled
    assert all(reason == "stop" for _, reason in cancelled)
