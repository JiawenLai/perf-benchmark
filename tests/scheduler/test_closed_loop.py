import asyncio

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.plugins.builtin.scheduler.closed_loop import ClosedLoopScheduler
from perf_benchmark.runtime.cancellation import CancellationToken


async def test_closed_loop_keeps_fixed_concurrency_and_refills(stage_context) -> None:
    active = 0
    maximum = 0
    calls = []

    class Runtime:
        async def prepare(self, run, ctx):
            calls.append("prepare")

        async def execute_turn(self, session, turn, ctx):
            nonlocal active, maximum
            active += 1
            maximum = max(maximum, active)
            calls.append(f"start:{turn.id}")
            await asyncio.sleep(0.01 if turn.id == "t1" else 0.04)
            calls.append(f"end:{turn.id}")
            active -= 1
            return {
                "choices": [{
                    "message": {"role": "assistant", "content": turn.id}
                }]
            }

        async def close(self):
            calls.append("close")

    run = Run(name="closed-loop", trials=[Trial(sessions=[
        Session(turns=[Turn(id=f"t{index}", request={})])
        for index in range(1, 5)
    ])])
    run.link()

    ctx = stage_context("scheduler", {"concurrency": 2}, run)
    ctx.run.executor_factory = Runtime
    result = await ClosedLoopScheduler().schedule(run, ctx)

    assert result is run
    assert maximum == 2
    assert calls.count("prepare") == calls.count("close") == 1
    assert calls.index("start:t3") < calls.index("end:t2")
    assert all(turn.status == "succeeded" for turn in run.turns)


async def test_cancellation_preserves_completed_turns(stage_context) -> None:
    token = CancellationToken()

    class Runtime:
        async def prepare(self, run, ctx):
            pass

        async def execute_turn(self, session, turn, ctx):
            if turn.id == "fast":
                return {"output": "complete"}
            await asyncio.sleep(10)
            return {}

        async def close(self):
            pass

    run = Run(name="cancel", trials=[Trial(sessions=[
        Session(turns=[Turn(id="fast", request={})]),
        Session(turns=[Turn(id="slow-1", request={})]),
        Session(turns=[Turn(id="slow-2", request={})]),
    ])])
    run.link()
    ctx = stage_context("scheduler", {"concurrency": 2}, run)
    ctx.run.cancellation = token
    ctx.run.executor_factory = Runtime

    task = asyncio.create_task(ClosedLoopScheduler().schedule(run, ctx))
    await asyncio.sleep(0.03)
    token.cancel("test cancellation")
    await asyncio.wait_for(task, timeout=1)
    run.finish()

    assert run.turns[0].status == "succeeded"
    assert [turn.status for turn in run.turns[1:]] == ["cancelled", "cancelled"]
    assert run.status == "cancelled"
