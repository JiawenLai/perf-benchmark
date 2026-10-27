"""Bounded whole-tree lanes with continual, independently identified replay."""
import asyncio
from dataclasses import replace
from time import perf_counter_ns

from perf_benchmark.core.validation import positive_int, positive_number
from perf_benchmark.pipeline.contracts import (
    AgentXReplayFact, LoadProfile, ResourceLimits, StopPlan, TrialPlan, TrialSchedulingFact,
)
from perf_benchmark.pipeline.contracts.scheduler import GraphReplayPlan, SchedulerPlugin
from perf_benchmark.pipeline.resources import finish_task
from perf_benchmark.pipeline.scheduling.causal import run_graph
from perf_benchmark.plugins import register_plugin
from .strategy import AgentXStrategy


def parse_settings(settings):
    allowed = {"max_active_graphs", "max_concurrency", "max_pending_requests", "duration_s", "time_scale",
               "trajectory_start_min_ratio", "trajectory_start_max_ratio", "cache_warmup_requests_per_lane",
               "warmup_timeout_s"}
    if set(settings) - allowed:
        raise ValueError("unknown agentx-replay setting")
    parsed = dict(settings)
    for name in ("max_active_graphs", "max_concurrency"):
        positive_int(parsed.get(name), name)
    positive_int(parsed.setdefault("max_pending_requests", parsed["max_concurrency"]), "max_pending_requests")
    positive_number(parsed.get("duration_s"), "duration_s")
    positive_number(parsed.setdefault("time_scale", 1.0), "time_scale")
    ratios = {"trajectory_start_min_ratio", "trajectory_start_max_ratio"}
    if ratios & set(parsed):
        if not ratios <= set(parsed):
            raise ValueError("both trajectory start ratios are required")
        GraphReplayPlan(parsed["trajectory_start_min_ratio"], parsed["trajectory_start_max_ratio"])
        positive_int(parsed.setdefault("cache_warmup_requests_per_lane", 10), "cache_warmup_requests_per_lane", allow_zero=True)
        positive_number(parsed.setdefault("warmup_timeout_s", 1800.0), "warmup_timeout_s")
    elif {"cache_warmup_requests_per_lane", "warmup_timeout_s"} & set(parsed):
        raise ValueError("warmup settings require trajectory start ratios")
    return parsed


@register_plugin(stage="scheduler", name="agentx-replay", settings_parser=parse_settings,
                 description="Whole causal trees in fixed lanes with sampled continuous replay")
class AgentXReplayScheduler(SchedulerPlugin):
    def __init__(self, settings):
        self.settings = settings

    async def schedule(self, trials, ctx):
        settings = self.settings
        maximum, pending = settings["max_concurrency"], settings["max_pending_requests"]
        plan = TrialPlan(
            "agentx-replay", StopPlan(duration_s=settings["duration_s"], on_exhausted="cycle"),
            ResourceLimits(maximum, pending, pending),
            LoadProfile("agentx-replay", max_active_graphs=settings["max_active_graphs"],
                        max_concurrency=maximum),
            graph_replay=(GraphReplayPlan(settings["trajectory_start_min_ratio"], settings["trajectory_start_max_ratio"])
                          if "trajectory_start_min_ratio" in settings else None),
        )
        strategy = AgentXStrategy(plan, settings, ctx.seed, cancellation=ctx.cancellation,
                                 warmup_requests=settings.get("cache_warmup_requests_per_lane", 0))
        async with trials.open(plan, strategy) as execution:
            await self._run(execution, strategy, ctx)

    async def _run(self, execution, strategy, ctx):
        runner, settings = execution.runner, self.settings
        origin = perf_counter_ns()
        strategy.start_replay(origin)
        active, coverage = {}, {}
        free_lanes = list(range(settings["max_active_graphs"]))
        offered = completed = offered_graphs = completed_graphs = 0
        lookahead = None
        source = aiter(execution.sessions)
        reason, stopped = "duration_elapsed", None
        cancel_guard = asyncio.create_task(ctx.cancellation.wait())
        failure_guard = asyncio.create_task(strategy.attempts.failed.wait())

        async def wait_deadline():
            await strategy.profiling_started.wait()
            await asyncio.sleep(max(0, (strategy.deadline_ns - perf_counter_ns()) / 1e9))

        deadline_guard = asyncio.create_task(wait_deadline())
        guards = {cancel_guard, failure_guard, deadline_guard}
        warmup_guard = None
        if strategy.snapshot_enabled:
            warmup_guard = asyncio.create_task(asyncio.wait_for(
                strategy.profiling_started.wait(), settings["warmup_timeout_s"],
            ))
            guards.add(warmup_guard)

        def stopped_at():
            now = perf_counter_ns()
            return min(now, strategy.deadline_ns) if strategy.deadline_ns is not None else now

        async def next_graph():
            nonlocal lookahead
            first = lookahead if lookahead is not None else await anext(source)
            node = first.turns[0].causal if first.turns else None
            if node is None:
                raise ValueError("agentx-replay requires nonempty causal Sessions")
            grouped, lookahead = [first], None
            async for session in source:
                current = session.turns[0].causal if session.turns else None
                if current is None or any(turn.causal is None or turn.causal.graph_id != current.graph_id for turn in session.turns):
                    raise ValueError("causal Session must belong to exactly one graph")
                if current.graph_id != node.graph_id:
                    lookahead = session
                    break
                grouped.append(session)
            return grouped

        def finished(source_id, fact, count):
            nonlocal completed, completed_graphs
            completed += count
            completed_graphs += int(fact.completed == fact.selected)
            previous = coverage.get(source_id)
            coverage[source_id] = replace(
                fact, graph_id=source_id,
                selected=fact.selected + (previous.selected if previous else 0),
                started=fact.started + (previous.started if previous else 0),
                completed=fact.completed + (previous.completed if previous else 0),
                blocked=fact.blocked + (previous.blocked if previous else 0),
                reason=fact.reason or (previous.reason if previous else None),
                instances=1 + (previous.instances if previous else 0),
            )

        async def submit(lane, *, initial):
            nonlocal offered, offered_graphs
            try:
                sessions = await next_graph()
            except StopAsyncIteration as exc:
                raise ValueError("agentx-replay requires a nonempty cycling graph stream") from exc
            if ctx.cancellation.is_cancelled():
                return
            source_id = sessions[0].turns[0].metadata.get("source_graph_id")
            if source_id is None:
                raise ValueError("graph replay must preserve source_graph_id")
            strategy.register_graph(sessions, lane, initial=initial)
            offered += len(sessions)
            offered_graphs += 1
            task = asyncio.create_task(run_graph(
                runner, strategy, sessions, perf_counter_ns(), settings["time_scale"],
                ctx.cancellation, lambda fact, count, key=source_id: finished(key, fact, count),
            ))
            active[task] = lane
            runner.record_queue("active_graphs", len(active))

        try:
            # Register every initial trajectory before releasing the shared primer clock.
            for lane in tuple(free_lanes):
                if ctx.cancellation.is_cancelled():
                    break
                free_lanes.remove(lane)
                await submit(lane, initial=True)
            if not ctx.cancellation.is_cancelled():
                strategy.seal_initial()
            while not ctx.cancellation.is_cancelled():
                if strategy.attempts.failure is not None:
                    raise strategy.attempts.failure
                if strategy.deadline_ns is not None and perf_counter_ns() >= strategy.deadline_ns:
                    break
                while free_lanes and not ctx.cancellation.is_cancelled():
                    if strategy.deadline_ns is not None and perf_counter_ns() >= strategy.deadline_ns:
                        break
                    await submit(free_lanes.pop(0), initial=False)
                done, _ = await asyncio.wait(set(active) | guards, return_when=asyncio.FIRST_COMPLETED)
                for task in done & set(active):
                    lane = active.pop(task)
                    await task
                    free_lanes.append(lane)
                runner.record_queue("active_graphs", len(active))
                if strategy.attempts.failure is not None:
                    raise strategy.attempts.failure
                if warmup_guard is not None and warmup_guard in done:
                    try:
                        await warmup_guard
                    except TimeoutError:
                        reason = "warmup_timeout"
                        raise
                    guards.remove(warmup_guard)
                    warmup_guard = None
                if cancel_guard in done or deadline_guard in done:
                    break
            stopped = stopped_at()
            if ctx.cancellation.is_cancelled():
                reason = ctx.cancellation.reason
                for task in active:
                    task.cancel()
            if active:
                await asyncio.gather(*active)
        except BaseException as exc:
            if reason != "warmup_timeout":
                reason = ("attempt_pending_overflow" if strategy.attempts.failure is not None else
                          ctx.cancellation.reason if ctx.cancellation.is_cancelled() else
                          "task_cancelled" if isinstance(exc, asyncio.CancelledError) else "scheduler_failed")
            raise
        finally:
            stopped = stopped or stopped_at()
            strategy.close_clock()
            for task in (*active, *guards):
                if not task.done():
                    task.cancel()
            await finish_task(asyncio.gather(*active, *guards, return_exceptions=True))
            finished_ns = perf_counter_ns()
            if reason == "duration_elapsed" and ctx.cancellation.is_cancelled():
                reason = ctx.cancellation.reason
            runner.record_queue("active_graphs", 0)
            replay = None
            if strategy.profiling_started_ns is not None:
                replay = AgentXReplayFact(
                    profiling_started_ns=strategy.profiling_started_ns, profiling_finished_ns=finished_ns,
                    profiling_duration_s=settings["duration_s"], warmup_completed=strategy.warmup_completed,
                    cache_isolation="unverified", offered_graphs=offered_graphs, completed_graphs=completed_graphs,
                )
            runner.record_scheduling(TrialSchedulingFact(
                offered_sessions=offered, admitted_sessions=completed, completed_sessions=completed,
                offered_attempts=strategy.attempts.offered, admitted_attempts=strategy.attempts.admitted,
                completed_attempts=strategy.attempts.completed, offering_started_ns=origin,
                session_offering_finished_ns=stopped, request_offering_finished_ns=strategy.attempts.last_offered_ns,
                offering_stopped_ns=stopped, drain_duration_ms=max(0, (finished_ns - stopped) / 1e6),
                demand_exhausted=False, termination_reason=reason, graph_coverage=tuple(coverage.values()), agentx=replay,
            ))
