"""Synthetic Workbench examples. These are UI fixtures, never serving evidence."""

import asyncio
from collections import Counter
from contextlib import AsyncExitStack
from dataclasses import asdict, fields, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from benchmarks.result_pipeline import request_events
from perf_benchmark.core.models import Run, Session, Trial, Turn, freeze_snapshot
from perf_benchmark.pipeline.context import MetricsContext, SaverContext
from perf_benchmark.pipeline.contracts.executor import AttemptPlan
from perf_benchmark.pipeline.contracts.facts import (
    ComparisonPoint, LoadProfile, RepetitionPlan, ResourceLimits, TrialFact, TrialSchedulingFact,
)
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.results.measurement import AttemptFact, OccupancyFact, TurnFact
from perf_benchmark.pipeline.results.metrics import MetricsRuntime
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.plugins.metrics.standard import StandardMetrics
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
from perf_benchmark.runtime.cancellation import CancellationToken

NS = 1_000_000_000
EXAMPLES = (
    ("demo-lifecycle", "轮次切换 · 已完成 / 运行中 / 待运行", "running", 1.0, False, 0),
    ("demo-baseline", "基准 · 并发 4 / 8 / 16", "succeeded", 1.0, False, 0),
    ("demo-candidate", "候选 · 并发 4 / 8 / 16", "succeeded", 0.78, False, 0),
    ("demo-errors", "异常请求 · 失败、取消与重试", "failed", 1.15, True, 0),
    ("demo-cancelled", "已取消 · 保留部分请求", "cancelled", 1.0, True, 0),
    ("demo-expired", "过期明细 · 汇总仍可查看", "succeeded", 1.0, False, 9),
)


def trial_events(trial_id, origin, base_ns, concurrency, speed, edges, count=96):
    """A bounded, deterministic stream with varied latency and token counts."""
    scheduled = []
    for i in range(count):
        _, _, turn, session = request_events(i, "prepared")
        start = base_ns + int((i // concurrency * 2.8 + i % concurrency * 0.025) * NS)
        ttft = int((0.07 + (i % 13) * 0.009) * speed * NS)
        spacing = int((0.024 + (i % 7) * 0.003) * speed * NS)
        samples = tuple((start + ttft + j * spacing, 16, 1) for j in range(48))
        end = samples[-1][0] + 2_000_000
        def iso(value):
            return (origin + timedelta(microseconds=(value - NS) // 1000)).isoformat()
        status = "failed" if edges and i % 16 == 1 else "cancelled" if edges and i % 16 == 2 else "succeeded"
        turn = replace(
            turn, trial_id=trial_id, id=f"{trial_id}:turn-{i}", session_id=f"{trial_id}:session-{i}",
            started_at=iso(start), finished_at=iso(end), status=status,
            error="模拟服务返回 HTTP 503" if status == "failed" else "模拟用户取消" if status == "cancelled" else None,
            requested_output_tokens=192, usage=freeze_snapshot({"prompt_tokens": 256 + i % 4 * 128, "completion_tokens": 192, "total_tokens": 448 + i % 4 * 128, "cached_tokens": 0 if i % 3 == 0 else 128}),
            metadata=freeze_snapshot({"synthetic": True, "dataset": "mock-qa", "category": ["问答", "代码", "摘要"][i % 3], "execution_fingerprint": sha256(b"demo-model-config").hexdigest()}),
            profile=replace(turn.profile, model="mock-inference-8b", body_bytes=2048 + i % 4 * 512, max_tokens=192),
            response_samples=samples, target_ns=start, offered_ns=start, admitted_ns=start,
            turn_started_ns=start, turn_completed_ns=end, request_ns=start, first_ns=samples[0][0],
            last_ns=samples[-1][0], response_completed_ns=end, output_event_count=48, output_chars=768,
        )
        if status != "succeeded":
            turn = replace(turn, response_samples=(), first_ns=None, last_ns=None,
                           usage=freeze_snapshot({}), http_status=503 if status == "failed" else None,
                           output_event_count=0, output_chars=0, finish_reason=None)
        elif edges and i % 16 == 3:
            turn = replace(turn, response_mode="non_stream", response_samples=(), first_ns=None, last_ns=None,
                           profile=replace(turn.profile, stream=False))
        elif edges and i % 16 == 4:
            turn = replace(turn, usage=freeze_snapshot({}))
        elif edges and i % 16 == 6:
            turn = replace(turn, output_kind="non_text", response_samples=(), first_ns=None, last_ns=None,
                           usage=freeze_snapshot({}), output_event_count=0, output_chars=0)
        session = replace(session, id=turn.session_id, trial_id=trial_id, status=status,
                          started_at=iso(start), finished_at=iso(end), error=turn.error,
                          target_ns=start, offered_ns=start, admitted_ns=start, started_ns=start,
                          completed_ns=end, succeeded_turns=int(status == "succeeded"))
        attempt = AttemptFact(**{f.name: getattr(turn, f.name) for f in fields(TurnFact)},
                              plan=freeze_snapshot(asdict(AttemptPlan())))
        terminal_events = []
        if edges and i % 16 == 5:
            retry_end = start + 20_000_000
            terminal_events.append(replace(attempt, status="failed", error="模拟首次连接失败", http_status=503,
                response_samples=(), first_ns=None, last_ns=None, usage=freeze_snapshot({}),
                turn_completed_ns=retry_end, response_completed_ns=retry_end, finished_at=iso(retry_end),
                output_event_count=0, output_chars=0, finish_reason=None, error_origin="http_status"))
            turn = replace(turn, attempts=2, request_ns=retry_end, total_started_ns=start)
            attempt = replace(attempt, attempts=2, request_ns=retry_end, total_started_ns=start)
        terminal_events.extend((attempt, turn, session))
        scheduled.append((start, 1, i, Session(id=session.id, trial_id=trial_id, ordinal=i,
            turns=[Turn(id=turn.id, session_id=session.id, request_payload_ref=PayloadRef(0, 0), profile=turn.profile,
                metadata={**dict(turn.metadata), "source_order": i, "source_session_id": f"mock-row-{i}", "source_turn_id": "0"})])))
        scheduled.append((end, 0, i, terminal_events))
    active = 0
    events = []
    for at, opening, _, value in sorted(scheduled):
        active += 1 if opening else -1
        if opening:
            events.extend((OccupancyFact(trial_id, "session_pending", at, 1),
                           OccupancyFact(trial_id, "session_pending", at, 0), value,
                           OccupancyFact(trial_id, "request_pending", at, 1),
                           OccupancyFact(trial_id, "request_pending", at, 0)))
        else:
            events.extend(value)
        events.extend((OccupancyFact(trial_id, "active_sessions", at, active),
                       OccupancyFact(trial_id, "in_flight", at, active)))
    return events


async def build_demo(root):
    root.mkdir(parents=True, exist_ok=False)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    manifest = []
    for index, (identity, name, status, speed, edges, days) in enumerate(EXAMPLES):
        origin = now - timedelta(days=days, minutes=30 - index * 3)
        directory = root / identity
        directory.mkdir()
        run = Run(id=identity, name=name, status="running", created_at=origin.isoformat(), started_at=origin.isoformat(),
                  metadata={"synthetic": True, "purpose": "UI demonstration only"})
        run.measurements.lifecycle.started_ns = NS
        token = CancellationToken()
        async with AsyncExitStack() as stack:
            saver = await SaverRuntime.create(SQLiteSaver({"path": str(directory / "results.db")}), run, SaverContext(directory, token))
            stack.push_async_callback(saver.close)
            metrics = await MetricsRuntime.create(StandardMetrics({}), MetricsContext(token, 42),
                publish_results=saver.write_results, wait_for_results=saver.wait_for_headroom)
            stack.push_async_callback(metrics.close)
            base_ns = NS
            for concurrency in ((4, 8, 16) if not edges else (8,)):
                snapshot = identity == "demo-lifecycle"
                trial_status = ("succeeded" if concurrency == 4 else "running" if concurrency == 8 else "pending") if snapshot else status
                trial = Trial(id=f"{identity}:c{concurrency}", name=f"并发 {concurrency}", status="running",
                    ordinal=len(run.trial_ids),
                    started_at=(origin + timedelta(microseconds=(base_ns - NS) // 1000)).isoformat())
                run.register_trial(trial)
                if snapshot:
                    trial.parameters["load_profile"] = {
                        "mode": "closed_loop", "target_concurrency": concurrency,
                        "load": {"ramp_up_s": 0, "hold_s": 3600},
                    }
                if trial_status == "pending":
                    trial.status, trial.started_at = "pending", None
                    await saver.write_trial(trial)
                    run.observe_trial(trial)
                    continue
                trial.measurements.lifecycle.started_ns = base_ns
                collector = await metrics.open_trial(trial)
                if trial_status == "running":
                    collector.record_load_started(base_ns)
                await saver.write_trial(trial)
                events = trial_events(trial.id, origin, base_ns, concurrency, speed, edges,
                                      count=32 if trial_status == "running" else 96)
                for offset in range(0, len(events), 100):
                    if trial_status == "running" and offset + 100 >= len(events):
                        # Exercise the ordinary one-second incremental publish path
                        # instead of finalizing an unfinished Trial for its charts.
                        await metrics.writer.flush()
                        await asyncio.sleep(1.05)
                    await collector.wait_for_headroom()
                    batch = events[offset:offset + 100]
                    for event in batch:
                        if isinstance(event, Session):
                            await saver.write_session(event)
                    metrics.writer.submit_many(tuple(event for event in batch if not isinstance(event, Session)))
                turns = [event for event in events if type(event) is TurnFact]
                attempts = [event for event in events if isinstance(event, AttemptFact)]
                counts = Counter(event.status for event in turns)
                last_ns = max(event.turn_completed_ns for event in turns)
                trial.status = trial_status
                trial.error = "模拟异常请求" if edges else None
                trial.session_count = trial.turn_count = len(turns)
                trial.succeeded_turns = counts["succeeded"]
                trial.failed_sessions = trial.failed_turns = counts["failed"]
                trial.cancelled_sessions = trial.cancelled_turns = counts["cancelled"]
                trial.finished_at = None if trial_status == "running" else (origin + timedelta(microseconds=(last_ns - NS) // 1000)).isoformat()
                trial.measurements.lifecycle.completed_ns = None if trial_status == "running" else last_ns
                fact = None if trial_status == "running" else TrialFact(trial.id, trial_status, LoadProfile("closed_loop", target_concurrency=concurrency),
                    ResourceLimits(concurrency, concurrency, concurrency),
                    ComparisonPoint("mock-concurrency", "concurrency", concurrency), RepetitionPlan(),
                    TrialSchedulingFact(offered_sessions=len(turns), admitted_sessions=len(turns), completed_sessions=len(turns),
                        offered_attempts=len(attempts), admitted_attempts=len(attempts), completed_attempts=len(attempts),
                        offering_started_ns=base_ns, request_offering_finished_ns=max(t.request_ns for t in turns),
                        session_offering_finished_ns=max(t.offered_ns for t in turns), demand_exhausted=trial_status != "running"),
                    execution_status=trial_status)
                try:
                    if trial_status == "running":
                        # Commit observed requests and time buckets, but do not invent
                        # the final distribution of an unfinished Trial.
                        await saver.write_trial(trial)
                    else:
                        report = await collector.finalize(trial, fact)
                        await saver.write_metric_points((*report.points, *report.groups))
                        await saver.write_trial(trial, replace(fact, validity=report.validity))
                finally:
                    await collector.close()
                run.observe_trial(trial)
                base_ns = last_ns + 2 * NS
            run.status, run.error = status, trial.error
            run.finished_at = trial.finished_at
            run.measurements.lifecycle.completed_ns = None if status == "running" else last_ns
            if status != "running":
                await saver.write_metric_points(await metrics.finalize(run))
            settings = {"enabled": False, "trace_mode": "benchmark", "targets": {}}
            await saver.write_run_measurement("observation_mode", settings)
            await saver.write_run_measurement("observation", {"settings": settings, "clock": {
                "monotonic_ns": NS, "unix_ns": int(origin.timestamp()) * NS, "uncertainty_ns": 0}})
            await saver.write_run_measurement("demo", {"synthetic": True, "seed": 42})
            stages = {stage: {
                "plugin": plugin, "status": "failed" if edges and stage == "executor" else "completed",
                "started_at": origin.isoformat(), "completed_at": run.finished_at,
                "started_ns": NS, "completed_ns": last_ns, "duration_s": (last_ns - NS) / NS,
            } for stage, plugin in (("loader", "mock"), ("normalization", "openqa"), ("selector", "all"),
                ("executor", "openai-chat"), ("scheduler", "turn-closed-loop"), ("metrics", "standard"), ("saver", "sqlite"), ("exporter", "html"))}
            if status == "running":
                for stage in ("executor", "scheduler", "metrics", "saver"):
                    stages[stage].update(status="started", completed_at=None, completed_ns=None, duration_s=None)
                stages.pop("exporter")
                for stage in ("loader", "normalization", "selector"):
                    stages[stage].update(completed_at=origin.isoformat(), completed_ns=NS, duration_s=0)
            await saver.write_run_measurement("stages", stages)
            await saver.finalize(run)
        manifest.append({"id": identity, "name": name, "status": status, "started_at": run.started_at, "finished_at": run.finished_at})
    return manifest
