import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
import json
from time import perf_counter_ns

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.hooks.contracts import HookContext
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.hooks.registry import HookRegistry, HookSpec
from perf_benchmark.pipeline.execution import ExecutionEngine
from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor
from perf_benchmark.plugins.metrics.standard import StandardMetrics
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
from perf_benchmark.plugins.scheduler._closed_loop import SessionScheduler
from perf_benchmark.runtime.attempt import AttemptPlan
from perf_benchmark.runtime.http_executor import HttpExecutorRuntime


@asynccontextmanager
async def execution(run_context, url, settings, policy=None, hook=None, count=2, mode="live"):
    run = Run(name="attempts")
    run.prepare()
    run.start()
    ctx = run_context("scheduler", {"concurrency": 1, **settings}, run)
    ctx.config["pipeline"].update(
        {
            "saver": {"plugin": "sqlite", "settings": {"path": "results.db"}},
            "metrics": {"plugin": "standard", "settings": {"memory_limit": "64MB"}},
        }
    )
    if hook:
        registry = HookRegistry()
        registry.register(HookSpec("request", lambda settings: hook, "request interceptor"))
        ctx.events = EventDispatcher(
            run,
            registry,
            {"events": {"request.before_send": [{"hook": "request"}]}},
            HookContext(run.id, run.name, ctx.base_dir),
        )
    trial = Trial(parameters={"concurrency": 1})
    run.register_trial(trial)
    trial.start()
    turns = []
    for i in range(count):
        payload = {"role": "user", "content": f"question-{i}"}
        if mode == "snapshot":
            payload = {"messages": [payload]}
        turns.append(
            Turn(
                id=f"turn-{i}",
                ordinal=i,
                context_mode=mode,
                requested_output_tokens=3,
                request_payload_ref=ctx.payloads.append(json.dumps(payload).encode()),
            )
        )
    ctx.payloads.seal()
    session = Session(id="session", trial_id=trial.id, turns=turns)
    session.link()
    async with AsyncExitStack() as scope:
        scope.callback(ctx.payloads.close)
        scope.push_async_callback(ctx.events.close)
        sink = await SQLiteSaver().open(run, ctx.stage("saver"))
        scope.push_async_callback(sink.close)
        metrics = await StandardMetrics().bind(
            run, ctx.stage("metrics"), publish_results=sink.write_results
        )
        scope.push_async_callback(metrics.close)
        collector = await metrics.open_trial(trial)
        scope.push_async_callback(collector.close)
        await sink.write_trial(trial)
        runtime = HttpExecutorRuntime(OpenAIChatExecutor(), {"base_url": url, "model": "normal"}, 1)
        trial_ctx = ctx.for_trial(run, trial, collector)
        engine = ExecutionEngine(
            run,
            runtime,
            collector,
            sink,
            trial_ctx,
            policy or SessionScheduler(),
            ctx.stage("scheduler"),
        )
        scope.push_async_callback(engine.close)
        await engine.open()
        engine.open_ready_window(1)
        yield engine, session, ctx, sink, collector
        trial.finish(
            cancellation_reason=ctx.cancellation.reason if ctx.cancellation.is_cancelled() else None
        )
        points = await collector.finalize(trial)
        await sink.write_trial(trial)
        await sink.write_metric_points(points)
        run.observe_trial(trial)
        run.finish()
        await sink.finalize(run)


async def send_stream(request, texts, *, disconnect=False):
    response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
    await response.prepare(request)
    for text in texts:
        await response.write(
            f"data: {json.dumps({'choices': [{'delta': {'content': text}}]})}\n\n".encode()
        )
    await response.write(b'data: {"usage":{"prompt_tokens":1,"completion_tokens":3}}\n\n')
    if disconnect:
        request.transport.close()
    else:
        await response.write(b"data: [DONE]\n\n")
    return response


@pytest.mark.parametrize("final_succeeds", [True, False])
async def test_expected_first_failure_does_not_mask_later_unexpected_failure(
    final_succeeds, run_context
):
    calls = 0

    class Policy(SessionScheduler):
        def plan_attempt(self, turn, attempt, ctx):
            return AttemptPlan(expected_status="failed") if attempt == 1 else AttemptPlan()

    async def handler(request):
        nonlocal calls
        calls += 1
        await request.read()
        if calls == 1 or not final_succeeds:
            return web.Response(status=503)
        return await send_stream(request, ["valid"])

    app = web.Application()
    app.router.add_post("/v1/chat/completions", handler)
    async with TestServer(app) as server:
        async with execution(
            run_context,
            str(server.make_url("")),
            {"retry": {"max_attempts": 2, "delay_s": 0}},
            Policy(),
            count=1,
        ) as (engine, session, ctx, sink, collector):
            await engine.prepare_session(session)
            await engine.run(session)
            assert calls == 2
            assert session.status == ("succeeded" if final_succeeds else "failed")
        assert engine.domain_run.status == session.status


@pytest.mark.parametrize("fault", ["model", "partial"])
async def test_retry_rebuilds_request_and_persists_each_attempt(fault, run_context):
    calls, requests = [], []

    class Hook:
        async def handle(self, event, payload, ctx):
            calls.append((event.turn_id, event.attempt, payload["parameters"]["model"]))
            if fault == "model" and event.turn_id == "turn-0" and event.attempt == 1:
                payload["parameters"]["model"] = "invalid"
            return payload

    class Policy(SessionScheduler):
        def retry_delay(self, result, ctx):
            if result.status == "failed" and result.attempt == 1:
                assert result.recoverable
                return 0.02
            return None

    async def handler(request):
        payload = await request.json()
        requests.append(payload)
        if payload["model"] == "invalid":
            return web.Response(status=400)
        return await send_stream(
            request,
            ["failed-prefix" if len(requests) == 1 else "valid"],
            disconnect=fault == "partial" and len(requests) == 1,
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", handler)
    async with TestServer(app) as server:
        async with execution(run_context, str(server.make_url("")), {}, Policy(), Hook()) as (
            engine,
            session,
            ctx,
            sink,
            collector,
        ):
            await engine.prepare_session(session)
            assert calls == [("turn-0", 1, "normal")]
            await engine.run(session)
            assert session.status == "succeeded"
            assert calls == [
                ("turn-0", 1, "normal"),
                ("turn-0", 2, "normal"),
                ("turn-1", 1, "normal"),
            ]
            assert requests[-1]["messages"][1]["content"] == "valid"
            assert "failed-prefix" not in json.dumps(requests[-1])
            await collector.runtime.writer.flush()
            await sink.flush()
            reader = await sink.finalize(engine.domain_run)
            rows = await asyncio.to_thread(reader.attempt_records, engine.domain_run.id)
            assert [(x["turn_id"], x["attempt"], x["status"]) for x in rows] == [
                ("turn-0", 1, "failed"),
                ("turn-0", 2, "succeeded"),
                ("turn-1", 1, "succeeded"),
            ]
            turns = await asyncio.to_thread(reader.turn_records, engine.domain_run.id)
            first = turns[0]
            assert first["measurements"]["request"]["attempts"] == 2
            assert first["metrics"]["turn_total_duration"]["statistics"]["value"] >= 20
            assert first["metrics"]["e2e"] == rows[1]["metrics"]["e2e"]
            if fault == "partial":
                assert rows[0]["measurements"]["output_event_count"] == 1


@pytest.mark.parametrize("action, retain", [("cancel", False), ("cancel", True), ("fail", False)])
async def test_scene_keeps_request_failure_separate_from_execution_result(
    action, retain, run_context
):
    requests, release = [], asyncio.Event()

    class Policy(SessionScheduler):
        def plan_attempt(self, turn, attempt, ctx):
            if turn.ordinal == 0:
                return AttemptPlan(
                    after_outputs=2,
                    action=action,
                    expected_status="failed" if action == "fail" else "cancelled",
                )
            return AttemptPlan()

    async def handler(request):
        requests.append(await request.json())
        if len(requests) > 1:
            return await send_stream(request, ["done"])
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(
            b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
            b'data: {"usage":{"completion_tokens":9}}\n\n'
            b'data: {"choices":[{"delta":{"content":"a"}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":"b"}}]}\n\n'
        )
        await release.wait()
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", handler)
    async with TestServer(app) as server:
        try:
            async with execution(
                run_context,
                str(server.make_url("")),
                {"continue_on_cancel": True, "retain_partial": retain},
                Policy(),
            ) as (engine, session, ctx, sink, collector):
                await engine.prepare_session(session)
                await asyncio.wait_for(engine.run(session), 3)
                assert session.status == "succeeded"
                assert session.turns[0].scenario_passed is True
                assert session.turns[0].status == ("failed" if action == "fail" else "cancelled")
                if action == "cancel":
                    history = requests[1]["messages"]
                    assert [x["content"] for x in history] == (
                        ["question-0", "ab", "question-1"]
                        if retain
                        else ["question-0", "question-1"]
                    )
                else:
                    assert len(requests) == 1
                await collector.runtime.writer.flush()
                reader = await sink.finalize(engine.domain_run)
                rows = await asyncio.to_thread(reader.attempt_records, engine.domain_run.id)
                first = rows[0]
                assert first["error_origin"] == "scenario"
                assert first["measurements"]["output_event_count"] == 2
                assert first["trigger_ns"] <= first["decision_ns"] <= first["applied_ns"]
                assert first["plan"]["after_outputs"] == 2
        finally:
            release.set()


@pytest.mark.parametrize("fragment", [1, 17, 65536])
async def test_control_uses_business_events_across_network_chunks(fragment, trial_context):
    from perf_benchmark.plugins.executor.openai_chat.response import ChatDecoder
    from perf_benchmark.runtime.attempt import AttemptSignal
    from perf_benchmark.runtime.http import ReceivedChunk
    from perf_benchmark.runtime.response import StreamDecoderPool

    signal = AttemptSignal(AttemptPlan(after_outputs=2))
    applied = asyncio.Event()
    signal.bind(applied.set)
    pool = StreamDecoderPool(1)
    handle = pool.open(
        "turn",
        attempt=1,
        decoder=ChatDecoder("sse", True),
        mode="sse",
        signal=signal,
        on_terminal=lambda: None,
    )
    data = (
        b'data: {"usage":{"completion_tokens":100}}\n\n'
        b'data: {"choices":[{"delta":{"content":"x"}}]}\n\n' * 2
    )
    try:
        for offset in range(0, len(data), fragment):
            handle.offer(ReceivedChunk(data[offset : offset + fragment], 100))
        decoded = await handle.finish()
        await asyncio.wait_for(applied.wait(), 1)
        assert len(decoded.trace.samples) == 2
        assert signal.trigger_ns == 100
        assert signal.decision_ns <= signal.applied_ns
    finally:
        signal.close()
        await pool.close()


async def test_control_timer_starts_at_first_output_not_request(trial_context):
    from perf_benchmark.runtime.attempt import AttemptSignal

    signal = AttemptSignal(AttemptPlan(after_first_output_ms=20))
    fired = asyncio.Event()
    signal.bind(fired.set)
    await asyncio.sleep(0.03)
    assert not fired.is_set()
    first = perf_counter_ns()
    signal.observe(1, first)
    await asyncio.wait_for(fired.wait(), 1)
    assert signal.trigger_ns == first + 20_000_000
    assert signal.applied_ns >= signal.trigger_ns
    signal.close()


@pytest.mark.parametrize(
    "control,actual_status",
    [
        ({"after_outputs": 3, "expected_status": "cancelled"}, "succeeded"),
        ({"after_outputs": 1, "expected_status": "failed"}, "cancelled"),
    ],
)
async def test_unmet_scene_fails_run_without_rewriting_request(control, actual_status, run_context):
    async def handler(request):
        await request.read()
        return await send_stream(request, ["done"])

    app = web.Application()
    app.router.add_post("/v1/chat/completions", handler)
    async with TestServer(app) as server:
        async with execution(
            run_context,
            str(server.make_url("")),
            {"control": control},
            count=1,
        ) as (engine, session, ctx, sink, collector):
            await engine.prepare_session(session)
            await engine.run(session)
            assert session.status == "failed"
            assert session.turns[0].status == actual_status
            assert session.turns[0].scenario_passed is False
        assert engine.domain_run.status == "failed"
