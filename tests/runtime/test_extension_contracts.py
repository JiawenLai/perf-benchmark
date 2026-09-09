
from perf_benchmark.pipeline.context import ExecutorContext
import asyncio
import json
from types import SimpleNamespace

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.pipeline.contracts.executor import (
    AttemptInput,
    AttemptPlan,
    ExecutorTrial,
)
from perf_benchmark.runtime.attempt import AttemptSignal, assess_result
from perf_benchmark.runtime.duplex import DuplexAdapter, DuplexExecutorPlugin, DuplexRequestSpec
from perf_benchmark.runtime.http import PreparedBody
from perf_benchmark.runtime.http_executor import HttpExecutorPlugin, HttpRequestSpec
from perf_benchmark.runtime.response import DecodedContent, OutputProgress, ResponseDecoder


class DataDecoder:
    value: bytes | dict | None
    def __init__(self, binary=False):
        self.binary, self.parts, self.value = binary, [], None

    def feed(self, frame):
        self.parts.append(frame.data)

    def finish(self, termination):
        if termination == "succeeded":
            body = b"".join(self.parts)
            self.value = body if self.binary else json.loads(body)
        usage = self.value.get("usage", {}) if isinstance(self.value, dict) else {}
        return DecodedContent(usage=usage, output_kind="audio" if self.binary else "other")


class DataHTTP(HttpExecutorPlugin):
    def __init__(self, kind, settings, file=None):
        super().__init__(settings)
        self.kind, self.file, self.opened, self.decoders = kind, file, [], []

    def build_request(self, value, settings):
        def body(spec):
            if self.file is not None:
                file = self.file.open("rb")
                self.opened.append(file)
                data = aiohttp.FormData()
                data.add_field("file", file, filename="speech.wav", content_type="audio/wav")
                data.add_field("model", spec.parameters["model"])
                return data
            if self.kind == "binary":
                return b"encoded input audio"
            inputs = (
                {"query": "search query", "documents": ["first document", "second document"]}
                if self.kind == "rerank"
                else {"input": ["first input", "second input"]}
            )
            payload = json.dumps({**inputs, **spec.parameters}).encode()
            return PreparedBody((payload,), len(payload))

        return HttpRequestSpec(
            settings["url"],
            {"model": "test"},
            body,
            mode="binary" if self.kind == "binary" else "json",
        )

    def create_decoder(self, request) -> ResponseDecoder:
        decoder = DataDecoder(request.mode == "binary")
        self.decoders.append(decoder)
        return decoder


@pytest.mark.parametrize("kind", ["embedding", "rerank", "binary", "multipart"])
async def test_http_protocols_share_exchange_and_retry_resources(kind, tmp_path, run_context):
    seen = []
    response = {
        "embedding": {"data": [{"index": 0, "embedding": [0.1, 0.2]}]},
        "rerank": {"results": [{"index": 1, "relevance_score": 0.9}]},
        "multipart": {"text": "recognized speech"},
    }.get(kind)
    file = tmp_path / "speech.wav"
    file.write_bytes(b"audio contents")

    async def request_handler(request):
        if kind == "multipart":
            data = await request.post()
            seen.append((data["file"].file.read(), data["model"]))
        elif kind == "binary":
            seen.append(await request.read())
        else:
            seen.append(await request.json())
        if len(seen) == 1:
            return web.Response(status=503)
        if kind == "binary":
            return web.Response(body=b"synthesized audio", content_type="audio/wav")
        return web.json_response(response)

    app = web.Application()
    app.router.add_post("/endpoint", request_handler)
    async with TestServer(app) as server:
        ctx = run_context("executor", {"url": str(server.make_url("/endpoint"))})
        from perf_benchmark.core.models import Run, Trial

        run, trial = Run(name="extension"), Trial()
        run.register_trial(trial)
        trial_ctx = ctx.for_trial(run, trial)
        turn = Turn(
            id="turn",
            input_kind="audio" if kind in {"binary", "multipart"} else kind,
            request_payload_ref=ctx.payloads.append(b"{}"),
        )
        ctx.payloads.seal()
        session = Session(turns=[turn])
        settings = {"url": str(server.make_url("/endpoint"))}
        plugin = DataHTTP(kind, settings, file if kind == "multipart" else None)
        runtime = await plugin.create_runtime(
            ExecutorTrial(trial.id), ExecutorContext(ctx.cancellation)
        )
        try:
            await runtime.prepare()
            results = []
            for attempt in (1, 2):
                value = AttemptInput.capture(
                    session, turn, {}, attempt=attempt, payloads=trial_ctx.payloads
                )
                prepared = await runtime.prepare_attempt(value)
                results.append(
                    await runtime.execute_attempt(prepared, AttemptSignal(AttemptPlan()))
                )
            assert results[0].status == "failed" and results[0].retryable
            assert results[1].status == "succeeded"
            assert results[1].request.response_mode == "non_stream"
            assert results[1].trace.samples == ()
            assert results[1].request.first_output_ns is None
            assert turn.measurements.request.started_ns is None
            assert len(plugin.decoders) == 2
            assert plugin.decoders[1].value == (
                b"synthesized audio" if kind == "binary" else response
            )
        finally:
            await runtime.close()
            ctx.payloads.close()
    assert seen[0] == seen[1]
    if kind == "multipart":
        assert len(plugin.opened) == 2 and all(file.closed for file in plugin.opened)
    elif kind == "embedding":
        assert seen[0]["input"] == ["first input", "second input"]
    elif kind == "rerank":
        assert seen[0]["query"] == "search query" and len(seen[0]["documents"]) == 2


class AudioDecoder:
    def __init__(self, request):
        self.request, self.outputs = request, []

    def feed(self, frame):
        value = frame.data
        if value["type"] in {"ended", "cancelled"}:
            return OutputProgress(terminal=True)
        self.outputs.append(value["audio"])
        return OutputProgress(0, audio_ms=value["duration_ms"])

    def finish(self, termination):
        if not self.request.retain_output:
            return DecodedContent(output_kind="audio")
        return DecodedContent(
            json.dumps(
                {"audio": self.outputs, "heard_ms": self.request.playback.consumed_ms}
            ).encode(),
            output_kind="audio",
        )


class AudioAdapter(DuplexAdapter):
    def __init__(self, settings, stopped):
        self.settings, self.stopped = settings, stopped

    def build_request(self, value, settings):
        return DuplexRequestSpec(
            self.settings["url"],
            {},
            lambda spec: value.turn.ordinal,
            mode="binary",
            streaming=True,
        )

    async def inputs(self, body, request):
        try:
            yield json.dumps({"type": "start", "key": request.key})
            if body == 0:
                await asyncio.Event().wait()
            yield json.dumps({"type": "input_done", "key": request.key})
        finally:
            self.stopped.set()

    def decode_event(self, frame):
        value = json.loads(frame.data)
        return (value["key"][0], value["key"][1]), SimpleNamespace(data=value, received_ns=frame.received_ns)

    def create_decoder(self, request):
        return AudioDecoder(request)

    def cancel(self, request, consumed_ms):
        return [json.dumps({"type": "cancel", "key": request.key, "heard_ms": consumed_ms})]


class AudioDuplex(DuplexExecutorPlugin):
    def __init__(self, settings):
        super().__init__(settings)
        self.input_stopped = asyncio.Event()

    def create_adapter(self, session, settings):
        return AudioAdapter(settings, self.input_stopped)


@pytest.mark.parametrize("acknowledge", [True, False])
@pytest.mark.parametrize("handshake_status", [None, 503])
async def test_duplex_receives_while_sending_and_isolates_late_attempts(
    acknowledge, handshake_status, run_context
):
    seen, sockets = [], []
    handshakes = 0

    async def websocket(request):
        nonlocal handshakes
        handshakes += 1
        if handshake_status and handshakes == 1:
            return web.Response(status=handshake_status)
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        sockets.append(ws)
        previous = None
        async for message in ws:
            value = json.loads(message.data)
            seen.append(value)
            if value["type"] == "start":
                if previous:
                    await ws.send_json(
                        {"type": "audio", "key": previous, "audio": "late", "duration_ms": 9999}
                    )
                await ws.send_json(
                    {"type": "audio", "key": value["key"], "audio": "current", "duration_ms": 10000}
                )
            elif value["type"] == "cancel":
                previous = value["key"]
                if acknowledge:
                    await ws.send_json({"type": "cancelled", "key": previous})
            elif value["type"] == "input_done":
                await ws.send_json({"type": "ended", "key": value["key"]})
        return ws

    app = web.Application()
    app.router.add_get("/duplex", websocket)
    async with TestServer(app) as server:
        settings = {"url": str(server.make_url("/duplex")), "cancel_timeout_seconds": 0.05}
        ctx = run_context("executor", settings)
        from perf_benchmark.core.models import Run, Trial

        run, trial = Run(name="extension"), Trial()
        run.register_trial(trial)
        trial_ctx = ctx.for_trial(run, trial)
        ref = ctx.payloads.append(b"{}")
        ctx.payloads.seal()
        turns = [
            Turn(
                id=f"turn-{n}",
                ordinal=n,
                input_kind="audio",
                context_mode="live",
                request_payload_ref=ref,
            )
            for n in range(3)
        ]
        session = Session(turns=turns)
        plugin = AudioDuplex(settings)
        runtime = await plugin.create_runtime(
            ExecutorTrial(trial.id), ExecutorContext(ctx.cancellation)
        )
        try:
            await runtime.prepare()
            prepared = await runtime.prepare_attempt(
                AttemptInput.capture(
                    session, turns[0], {}, attempt=1, payloads=trial_ctx.payloads
                )
            )
            attempt = 1
            if handshake_status:
                result = await runtime.execute_attempt(
                    prepared, AttemptSignal(AttemptPlan())
                )
                assert result.status == "failed" and result.request.http_status == 503
                assert result.retryable and result.recoverable
                attempt = 2
                prepared = await runtime.prepare_attempt(
                    AttemptInput.capture(
                        session,
                        turns[0],
                        {},
                        attempt=attempt,
                        payloads=trial_ctx.payloads,
                    )
                )
            signal = AttemptSignal(AttemptPlan(after_outputs=1))
            result = await asyncio.wait_for(
                runtime.execute_attempt(prepared, signal), 3
            )
            assert result.status == "cancelled"
            assert result.recoverable == acknowledge
            assert plugin.input_stopped.is_set()
            assert result.trigger_ns is not None and result.decision_ns is not None and result.applied_ns is not None
            assert result.trigger_ns <= result.decision_ns <= result.applied_ns
            (cancel,) = [value for value in seen if value["type"] == "cancel"]
            assert 0 <= cancel["heard_ms"] < 10000
            assert result.continuation_payload is not None
            partial = json.loads(result.continuation_payload)
            assert partial["audio"] == ["current"]
            assert 0 <= partial["heard_ms"] < 10000
            prepared = await runtime.prepare_attempt(
                AttemptInput.capture(
                    session, turns[1], {}, attempt=1, payloads=trial_ctx.payloads
                )
            )
            result = await asyncio.wait_for(
                runtime.execute_attempt(prepared, AttemptSignal(AttemptPlan())),
                3,
            )
            if acknowledge:
                assert result.status == "succeeded"
                assert result.continuation_payload is not None
                assert json.loads(result.continuation_payload)["audio"] == ["current"]
                assert result.request.output_event_count == 1
            else:
                assert result.status == "failed" and result.fatal_error is not None
                assert len([x for x in seen if x["type"] == "start"]) == 1
            assert len(sockets) == 1
            assert handshakes == (2 if handshake_status else 1)
        finally:
            await runtime.close_session(session.id)
            await runtime.close()
            ctx.payloads.close()


def test_playback_does_not_consume_during_buffer_underrun(monkeypatch):
    from perf_benchmark.runtime import response

    clock = [1_000_000_000]
    monkeypatch.setattr(response, "perf_counter_ns", lambda: clock[0])
    playback = response.Playback()
    playback.offer(100, clock[0])
    clock[0] += 500_000_000
    assert playback.consumed_ms == 100
    playback.offer(100, clock[0])
    assert playback.consumed_ms == 100
    clock[0] += 50_000_000
    assert playback.consumed_ms == 150
    playback.stop(clock[0])
    clock[0] += 500_000_000
    playback.offer(1000, clock[0])
    assert playback.consumed_ms == 150


async def test_decoder_implementation_errors_cannot_pass_an_expected_failure(run_context):
    class Broken(DataHTTP):
        def create_decoder(self, request):
            class Decoder:
                def feed(self, frame):
                    raise ValueError("implementation bug")

                def finish(self, termination):
                    return DecodedContent()

            return Decoder()

    async def handler(request):
        await request.read()
        return web.json_response({"data": []})

    app = web.Application()
    app.router.add_post("/endpoint", handler)
    async with TestServer(app) as server:
        ctx = run_context("executor", {"url": str(server.make_url("/endpoint"))})
        from perf_benchmark.core.models import Run, Trial

        run, trial = Run(name="decoder bug"), Trial()
        run.register_trial(trial)
        context = ctx.for_trial(run, trial)
        turn = Turn(request_payload_ref=ctx.payloads.append(b"{}"))
        session = Session(turns=[turn])
        settings = {"url": str(server.make_url("/endpoint"))}
        runtime = await Broken("embedding", settings).create_runtime(
            ExecutorTrial(trial.id), ExecutorContext(ctx.cancellation)
        )
        try:
            await runtime.prepare()
            request = await runtime.prepare_attempt(
                AttemptInput.capture(
                    session, turn, {}, attempt=1, payloads=context.payloads
                )
            )
            plan = AttemptPlan(expected_status="failed")
            result = await runtime.execute_attempt(request, AttemptSignal(plan))
            assess_result(result, plan)
            assert isinstance(result.fatal_error, ValueError)
            assert result.error_origin == "tool" and result.scenario_passed is False
        finally:
            await runtime.close()
            ctx.payloads.close()
