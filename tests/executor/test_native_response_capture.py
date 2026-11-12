"""Exercise quality capture through the real protocol decoders and native bridge."""

import asyncio
import json

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark import _native
from tests.runtime.native_support import request


def _sse(*events):
    return web.Response(
        text="".join(
            "data: " + (event if isinstance(event, str) else json.dumps(event)) + "\n\n"
            for event in events
        ),
        content_type="text/event-stream",
    )


def _chat(answer, **extra):
    return {"choices": [{"index": 0, "message": {"content": answer, **extra}}]}


def _completion(answer):
    return {"choices": [{"index": 0, "text": answer, "finish_reason": "stop"}]}


def _response(answer):
    return {
        "status": "completed",
        "output": [
            {"type": "reasoning", "summary": [{"type": "summary_text", "text": "private"}]},
            {"type": "message", "role": "assistant", "content": [
                {"type": "output_text", "text": answer},
            ]},
            {"type": "function_call", "arguments": "private"},
        ],
    }


@pytest.mark.parametrize(("protocol", "stream", "reply"), [
    ("openai-chat", False, lambda: web.json_response(_chat("答案!", reasoning_content="private"))),
    ("openai-chat", True, lambda: _sse(
        {"choices": [{"index": 0, "delta": {"content": "答", "reasoning": "private"}}]},
        {"choices": [{"index": 0, "delta": {"content": "案!"}}]},
        {"choices": [{"index": 0, "message": {"content": "答案!"}, "finish_reason": "stop"}]},
        "[DONE]",
    )),
    ("openai-completions", False, lambda: web.json_response(_completion("答案!"))),
    ("openai-completions", True, lambda: _sse(
        {"choices": [{"index": 0, "text": "答", "finish_reason": None}]},
        _completion("案!"),
        "[DONE]",
    )),
    ("openai-responses", False, lambda: web.json_response(_response("答案!"))),
    ("openai-responses", True, lambda: _sse(
        {"type": "response.reasoning_text.delta", "delta": "private"},
        {"type": "response.output_text.delta", "delta": "答", "output_index": 1, "content_index": 0},
        {"type": "response.output_text.delta", "delta": "案!", "output_index": 1, "content_index": 0},
        {"type": "response.output_text.done", "text": "答案!", "output_index": 1, "content_index": 0},
        {"type": "response.completed", "response": _response("答案!")},
    )),
    ("openai-responses", True, lambda: _sse(
        {"type": "response.completed", "response": _response("答案!")},
    )),
])
async def test_capture_only_the_answer_through_all_text_decoders(protocol, stream, reply):
    async def respond(_):
        return reply()

    app = web.Application()
    app.router.add_post("/", respond)
    async with TestServer(app) as server:
        trial = _native.create_trial(protocol, quality_budget=_native.QualityBudget(16384, 4096))
        try:
            result = await request(trial, {"url": str(server.make_url("/")), "stream": stream})
        finally:
            await trial.close()
    assert result.status == "succeeded"
    assert result.quality_complete is True
    assert result.quality_reason is None
    assert result.quality_body.byte_count == 7
    assert await asyncio.to_thread(_read_body, result.quality_body) == "答案!".encode()


def _read_body(handle):
    try:
        return b"".join(iter(lambda: handle.read_chunk(2), b""))
    finally:
        handle.release()


@pytest.mark.parametrize(("protocol", "reply"), [
    ("openai-chat", lambda: _sse(
        {"choices": [{"index": 0, "delta": {"content": "first"}}]},
        {"choices": [{"index": 1, "delta": {"content": "second"}}]},
        "[DONE]",
    )),
    ("openai-completions", lambda: _sse(
        {"choices": [{"index": 0, "text": "first", "finish_reason": None}]},
        {"choices": [{"index": 1, "text": "second", "finish_reason": "stop"}]},
        "[DONE]",
    )),
    ("openai-responses", lambda: _sse(
        {"type": "response.output_text.delta", "delta": "first", "output_index": 0},
        {"type": "response.output_text.delta", "delta": "second", "output_index": 1},
        {"type": "response.completed", "response": _response("firstsecond")},
    )),
])
async def test_multiple_candidates_discard_even_the_first_answer(protocol, reply):
    async def respond(_):
        return reply()

    app = web.Application()
    app.router.add_post("/", respond)
    async with TestServer(app) as server:
        trial = _native.create_trial(protocol, quality_budget=_native.QualityBudget(16384, 4096))
        try:
            result = await request(trial, {"url": str(server.make_url("/")), "stream": True})
        finally:
            await trial.close()
    assert result.quality_body is None
    assert result.quality_complete is False
    assert result.quality_reason == "multiple_candidates"


async def test_aborted_stream_keeps_bounded_partial_answer():
    async def respond(_):
        return _sse({"choices": [{"delta": {"content": "partial", "reasoning": "private"}}]})

    app = web.Application()
    app.router.add_post("/", respond)
    async with TestServer(app) as server:
        trial = _native.create_trial("openai-chat", quality_budget=_native.QualityBudget(16384, 4096))
        try:
            result = await request(trial, {"url": str(server.make_url("/")), "stream": True})
        finally:
            await trial.close()
    assert result.status == "failed"
    assert result.quality_complete is False
    assert result.quality_reason == "response_incomplete"
    assert await asyncio.to_thread(_read_body, result.quality_body) == b"partial"


async def test_budget_spans_trials_and_queued_handles_release_once():
    async def respond(req):
        return web.json_response(_chat(req.match_info["answer"]))

    app = web.Application()
    app.router.add_post("/{answer}", respond)
    async with TestServer(app) as server:
        budget = _native.QualityBudget(4500, 4096)
        left = _native.create_trial("openai-chat", quality_budget=budget)
        right = _native.create_trial("openai-chat", quality_budget=budget)
        args = {"url": str(server.make_url("/ok"))}
        try:
            queued = await request(left, args)
            blocked = await request(right, args)
            assert blocked.status == "succeeded"
            assert blocked.quality_reason == "memory_budget_exhausted"
            assert blocked.quality_body is None
            queued.quality_body.release()
            queued.quality_body.release()
            accepted = await request(right, args)
            still_blocked = await request(left, args)
            assert still_blocked.quality_reason == "memory_budget_exhausted"
            assert await asyncio.to_thread(_read_body, accepted.quality_body) == b"ok"
        finally:
            await left.close()
            await right.close()


async def test_response_byte_limit_releases_prefix_and_does_not_fail_request():
    async def respond(req):
        return _sse(
            {"choices": [{"delta": {"content": req.match_info["answer"]}}]},
            {"choices": [{"delta": {"content": "!"}}]},
            "[DONE]",
        )

    app = web.Application()
    app.router.add_post("/{answer}", respond)
    async with TestServer(app) as server:
        trial = _native.create_trial("openai-chat", quality_budget=_native.QualityBudget(128, 4))
        try:
            too_large = await request(trial, {"url": str(server.make_url("/答案")), "stream": True})
            at_limit = await request(trial, {"url": str(server.make_url("/答")), "stream": True})
        finally:
            await trial.close()
    assert too_large.status == "succeeded"
    assert too_large.quality_reason == "response_too_large"
    assert too_large.quality_body is None
    assert await asyncio.to_thread(_read_body, at_limit.quality_body) == "答!".encode()


async def test_disabled_trial_has_no_capture_even_for_a_text_response():
    async def respond(_):
        return web.json_response(_chat("ordinary output"))

    app = web.Application()
    app.router.add_post("/", respond)
    async with TestServer(app) as server:
        trial = _native.create_trial("openai-chat")
        try:
            result = await request(trial, {"url": str(server.make_url("/"))})
        finally:
            await trial.close()
    assert result.status == "succeeded"
    assert result.quality_complete is None
    assert result.quality_reason is None
    assert result.quality_body is None


async def test_bridge_offers_handle_with_identity_and_preserves_live_continuation(trial_context):
    from perf_benchmark.core.models import Session, Turn
    from perf_benchmark.pipeline.context import ExecutorContext
    from perf_benchmark.pipeline.contracts.executor import AttemptInput, AttemptPlan, ExecutorTrial
    from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor, validate
    from perf_benchmark.runtime.attempt import AttemptSignal

    class Receiver:
        native_budget = _native.QualityBudget(8192, 4096)
        def __init__(self):
            self.items = []
        def offer(self, *identity, **capture):
            self.items.append((identity, capture))

    async def respond(_):
        return web.json_response(_chat("answer", reasoning_content="private"))

    app = web.Application()
    app.router.add_post('/v1/chat/completions', respond)
    ctx = trial_context("executor")
    payload = ctx.payloads.append(b'{"messages":[{"role":"user","content":"secret"}]}')
    ctx.payloads.seal()
    turn = Turn(id="turn", request_payload_ref=payload, requested_output_tokens=2, context_mode="live")
    session = Session(id="session", turns=[turn, Turn(id="next", request_payload_ref=payload)])
    receiver = Receiver()
    async with TestServer(app) as server:
        plugin = OpenAIChatExecutor(validate({"base_url": str(server.make_url('')), "model": "test", "stream": False}))
        runtime = await plugin.create_runtime(ExecutorTrial("trial"), ExecutorContext(ctx.cancellation, receiver))
        try:
            await runtime.prepare()
            prepared = await runtime.prepare_attempt(AttemptInput.capture(session, turn, {}, attempt=2, payloads=ctx.payloads))
            result = await runtime.execute_attempt(prepared, AttemptSignal(AttemptPlan()))
        finally:
            await runtime.close()
            await ctx.events.close()
    assert result.quality_captured is True
    assert result.continuation_payload is not None
    assert json.loads(result.continuation_payload)["reasoning_content"] == "private"
    identity, capture = receiver.items.pop()
    assert identity == ("trial", "session", "turn", 2)
    assert capture["complete"] is True
    assert await asyncio.to_thread(_read_body, capture["handle"]) == b"answer"


@pytest.mark.parametrize("source", ["settings", "dataset"])
async def test_multiple_candidates_rejected_before_request_preparation(trial_context, source):
    from perf_benchmark.core.models import Session, Turn
    from perf_benchmark.pipeline.context import ExecutorContext
    from perf_benchmark.pipeline.contracts.executor import AttemptInput, ExecutorTrial
    from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor, validate
    from types import SimpleNamespace
    ctx = trial_context("executor")
    payload = ctx.payloads.append(json.dumps({"messages": [], **({"n": 2} if source == "dataset" else {})}).encode())
    ctx.payloads.seal()
    turn = Turn(id="turn", request_payload_ref=payload, requested_output_tokens=2)
    session = Session(id="session", turns=[turn])
    receiver = SimpleNamespace(native_budget=_native.QualityBudget(8192, 4096))
    plugin = OpenAIChatExecutor(validate({"base_url": "http://127.0.0.1:1", "model": "test", "extra_body": {"n": 2} if source == "settings" else {}}))
    runtime = await plugin.create_runtime(ExecutorTrial("trial"), ExecutorContext(ctx.cancellation, receiver))
    try:
        await runtime.prepare()
        with pytest.raises(ValueError, match="single candidate"):
            await runtime.prepare_attempt(AttemptInput.capture(session, turn, {}, attempt=1, payloads=ctx.payloads))
        assert runtime.native.active_count == 0
    finally:
        await runtime.close()
        await ctx.events.close()


@pytest.mark.parametrize(("protocol", "reply", "reason"), [
    ("openai-chat", lambda: _sse(
        {"choices": [{"delta": {"content": "prefix"}}]},
        {"choices": [{"message": {"content": "changed"}, "finish_reason": "stop"}]},
        "[DONE]"), "ambiguous_answer"),
    ("openai-responses", lambda: _sse(
        {"type": "response.output_text.delta", "delta": "prefix"},
        {"type": "response.completed", "response": _response("changed")}), "ambiguous_answer"),
    ("openai-chat", lambda: web.json_response(_chat(None, reasoning_content="private", tool_calls=[{"type": "function", "function": {"name": "f", "arguments": "private"}}])), "no_text"),
    ("openai-chat", lambda: web.json_response({"choices": [{"message": {"role": "user", "content": "private"}}]}), "ambiguous_answer"),
    ("openai-responses", lambda: web.json_response({"status": "completed", "output": [{"type": "message", "role": "user", "content": [{"type": "output_text", "text": "private"}]}]}), "ambiguous_answer"),
])
async def test_capture_ambiguity_and_non_answer_content(protocol, reply, reason):
    async def respond(_):
        return reply()
    app = web.Application()
    app.router.add_post('/', respond)
    # Select streaming from the fixture's actual HTTP content type.
    streaming = reply().content_type == "text/event-stream"
    async with TestServer(app) as server:
        trial = _native.create_trial(protocol, quality_budget=_native.QualityBudget(8192, 4096))
        try:
            result = await request(trial, {"url": str(server.make_url('/')), "stream": streaming})
        finally:
            await trial.close()
    assert result.quality_reason == reason
    assert result.quality_body is None
    assert result.quality_complete is False


async def test_handle_rejects_loop_reads_and_oversized_chunks_and_drop_releases_budget():
    import gc
    async def respond(_):
        return web.json_response(_chat("answer"))
    app = web.Application()
    app.router.add_post('/', respond)
    async with TestServer(app) as server:
        trial = _native.create_trial("openai-chat", quality_budget=_native.QualityBudget(4096, 4096))
        try:
            result = await request(trial, {"url": str(server.make_url('/'))})
            with pytest.raises(RuntimeError, match="sender thread"):
                result.quality_body.read_chunk(6)
            with pytest.raises(ValueError, match="chunk size"):
                await asyncio.to_thread(result.quality_body.read_chunk, 65537)
            with pytest.raises(ValueError, match="chunk size"):
                await asyncio.to_thread(result.quality_body.read_chunk, 0)
            assert await asyncio.to_thread(_read_body, result.quality_body) == b"answer"
            abandoned = await request(trial, {"url": str(server.make_url('/'))})
            del abandoned
            gc.collect()
            replacement = await request(trial, {"url": str(server.make_url('/'))})
            assert await asyncio.to_thread(_read_body, replacement.quality_body) == b"answer"
        finally:
            await trial.close()


async def test_cancelled_request_moves_partial_body_independently_of_transport():
    from tests.runtime.native_support import command
    sent = asyncio.Event()
    release_server = asyncio.Event()
    async def respond(req):
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(req)
        await response.write(b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n')
        sent.set()
        await release_server.wait()
        return response
    app = web.Application()
    app.router.add_post('/', respond)
    async with TestServer(app) as server:
        trial = _native.create_trial("openai-chat", quality_budget=_native.QualityBudget(4096, 4096))
        try:
            attempt = trial.submit(_native.PreparedBody((), 0), command(url=str(server.make_url('/')), stream=True,
                plan={"after_outputs": 1, "action": "cancel"}))
            await sent.wait()
            result = await attempt.result()
            await attempt.settled()
        finally:
            release_server.set()
            await trial.close()
    assert result.status == "cancelled"
    assert result.quality_reason == "response_incomplete"
    assert result.quality_complete is False
    assert trial.active_count == 0
    assert await asyncio.to_thread(_read_body, result.quality_body) == b"partial"


@pytest.mark.parametrize(("protocol", "body"), [
    ("openai-chat", {"choices": [{"message": {"content": "truncated"}, "finish_reason": "length"}]}),
    ("openai-completions", {"choices": [{"index": 0, "text": "truncated", "finish_reason": "length"}]}),
    ("openai-responses", {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "error": None,
        "output": [{"type": "message", "content": [{"type": "output_text", "text": "truncated"}]}]}),
])
async def test_successful_output_budget_terminal_is_incomplete_for_quality(protocol, body):
    async def respond(_):
        return web.json_response(body)
    app = web.Application()
    app.router.add_post('/', respond)
    async with TestServer(app) as server:
        trial = _native.create_trial(protocol, quality_budget=_native.QualityBudget(4096, 4096))
        try:
            result = await request(trial, {"url": str(server.make_url('/'))})
        finally:
            await trial.close()
    assert result.status == "succeeded"
    assert result.quality_complete is False
    assert result.quality_reason == "response_incomplete"
    assert await asyncio.to_thread(_read_body, result.quality_body) == b"truncated"


@pytest.mark.parametrize('payload', [
    {"prompt": "SECRET_PROMPT", "echo": True},
    {"prompt": ["one", "two"], "n": 1},
    {"prompt": [[1, 2], [3, 4]], "n": 1},
])
async def test_completion_capture_rejects_echo_or_prompt_batch_before_send(trial_context, payload):
    from types import SimpleNamespace
    from perf_benchmark.core.models import Session, Turn
    from perf_benchmark.pipeline.context import ExecutorContext
    from perf_benchmark.pipeline.contracts.executor import AttemptInput, AttemptPlan, ExecutorTrial
    from perf_benchmark.plugins.executor.openai_completions import OpenAICompletionsExecutor, validate
    from perf_benchmark.runtime.attempt import AttemptSignal

    received, offers = [], []
    async def respond(req):
        received.append(await req.json())
        return web.json_response({"choices": [{"index": 0, "text": "SECRET_PROMPTanswer", "finish_reason": "stop"}],
                                  "usage": {"completion_tokens": 2}})
    app = web.Application()
    app.router.add_post('/v1/completions', respond)
    ctx = trial_context('executor')
    ref = ctx.payloads.append(json.dumps(payload).encode())
    ctx.payloads.seal()
    turn = Turn(id='turn', input_kind='completion', request_payload_ref=ref, requested_output_tokens=2)
    session = Session(id='session', turns=[turn])
    receiver = SimpleNamespace(native_budget=_native.QualityBudget(4096, 4096),
                               offer=lambda *args, **kwargs: offers.append(kwargs))
    async with TestServer(app) as server:
        plugin = OpenAICompletionsExecutor(validate({"base_url": str(server.make_url('')), "model": "test", "stream": False}))
        runtime = await plugin.create_runtime(ExecutorTrial('trial'), ExecutorContext(ctx.cancellation, receiver))
        try:
            await runtime.prepare()
            with pytest.raises(ValueError, match='quality capture'):
                prepared = await runtime.prepare_attempt(AttemptInput.capture(session, turn, {}, attempt=1, payloads=ctx.payloads))
                await runtime.execute_attempt(prepared, AttemptSignal(AttemptPlan()))
            assert received == []
            assert offers == []
        finally:
            for offer in offers:
                if offer['handle'] is not None:
                    offer['handle'].release()
            await runtime.close()
            await ctx.events.close()


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('event', [
    {"type": "response.output_text.done", "text": {"provider": "ignored extension"}},
    {"type": "response.output_text.delta", "delta": "answer", "output_index": "0"},
    {"type": "response.output_text.delta", "delta": "answer", "content_index": []},
])
async def test_capture_only_metadata_never_changes_formal_response_status(enabled, event):
    async def respond(_):
        return _sse(event, {"type": "response.completed", "response": _response('answer')})
    app = web.Application()
    app.router.add_post('/', respond)
    async with TestServer(app) as server:
        kwargs = {'quality_budget': _native.QualityBudget(4096, 4096)} if enabled else {}
        trial = _native.create_trial('openai-responses', **kwargs)
        try:
            result = await request(trial, {'url': str(server.make_url('/')), 'stream': True})
        finally:
            await trial.close()
    assert result.status == 'succeeded'
    assert result.error is None
    if enabled:
        assert result.quality_reason == 'ambiguous_answer'
        assert result.quality_body is None
    else:
        assert result.quality_complete is None


@pytest.mark.parametrize('enabled', [False, True])
async def test_capture_only_role_type_does_not_change_formal_response_status(enabled):
    body = _response('answer')
    body['output'][1]['role'] = {'provider': 'extension'}
    async def respond(_):
        return web.json_response(body)
    app = web.Application()
    app.router.add_post('/', respond)
    async with TestServer(app) as server:
        kwargs = {'quality_budget': _native.QualityBudget(4096, 4096)} if enabled else {}
        trial = _native.create_trial('openai-responses', **kwargs)
        try:
            result = await request(trial, {'url': str(server.make_url('/'))})
        finally:
            await trial.close()
    assert result.status == 'succeeded'
    assert result.quality_reason == ('ambiguous_answer' if enabled else None)
    assert result.quality_body is None


@pytest.mark.parametrize('stream', [False, True])
async def test_responses_single_candidate_multipart_answer_matches(stream):
    parts = ['hello', '世界!😀\n"\\']
    body = {'status': 'completed', 'output': [{'type': 'message', 'role': 'assistant',
        'content': [{'type': 'output_text', 'text': part} for part in parts]}]}
    async def respond(_):
        if not stream:
            return web.json_response(body)
        events = []
        for index, text in enumerate(parts):
            events += [
                {'type': 'response.output_text.delta', 'delta': text, 'output_index': 0, 'content_index': index},
                {'type': 'response.output_text.done', 'text': text, 'output_index': 0, 'content_index': index},
            ]
        return _sse(*events, {'type': 'response.completed', 'response': body})
    app = web.Application()
    app.router.add_post('/', respond)
    async with TestServer(app) as server:
        trial = _native.create_trial('openai-responses', quality_budget=_native.QualityBudget(4096, 4096))
        try:
            result = await request(trial, {'url': str(server.make_url('/')), 'stream': stream})
        finally:
            await trial.close()
    assert result.status == 'succeeded'
    assert result.quality_complete is True
    assert await asyncio.to_thread(_read_body, result.quality_body) == ''.join(parts).encode()


@pytest.mark.parametrize('payload', [
    {'prompt': 'one'}, {'prompt': ['one']}, {'prompt': [1, 2, 3]}, {'prompt': [[1, 2, 3]]},
    {'prompt': 'escaped\n\"😀', 'echo': False, 'n': 1},
])
def test_single_completion_prompt_shapes_are_accepted_without_decoding_text(payload):
    _native.validate_single_candidate('openai-completions', json.dumps(payload).encode())


@pytest.mark.parametrize('enabled', [False, True])
async def test_invalid_done_unicode_invalidates_capture_only(enabled):
    async def respond(_):
        return _sse({'type': 'response.output_text.done', 'text': '\ud800'},
                    {'type': 'response.completed', 'response': _response('answer')})
    app = web.Application()
    app.router.add_post('/', respond)
    async with TestServer(app) as server:
        kwargs = {'quality_budget': _native.QualityBudget(4096, 4096)} if enabled else {}
        trial = _native.create_trial('openai-responses', **kwargs)
        try:
            result = await request(trial, {'url': str(server.make_url('/')), 'stream': True})
        finally:
            await trial.close()
    assert result.status == 'succeeded'
    assert result.quality_reason == ('ambiguous_answer' if enabled else None)
    assert result.quality_body is None


async def test_multipart_done_only_snapshots_use_existing_bounded_buffer():
    parts = ['first', '\b\f\t\r\n世界😀"\\/']
    body = {'status': 'completed', 'output': [{'type': 'message', 'role': 'assistant',
        'content': [{'type': 'output_text', 'text': part} for part in parts]}]}
    async def respond(_):
        return _sse(*[{'type': 'response.output_text.done', 'text': part, 'content_index': index}
                      for index, part in enumerate(parts)],
                    {'type': 'response.completed', 'response': body})
    app = web.Application()
    app.router.add_post('/', respond)
    async with TestServer(app) as server:
        # Exact UTF-8 byte cap accepts this answer without extra snapshot storage.
        byte_count = len(''.join(parts).encode())
        trial = _native.create_trial('openai-responses', quality_budget=_native.QualityBudget(byte_count, byte_count))
        try:
            result = await request(trial, {'url': str(server.make_url('/')), 'stream': True})
        finally:
            await trial.close()
    assert result.status == 'succeeded'
    assert result.quality_complete is True
    assert result.quality_body.byte_count == byte_count
    assert await asyncio.to_thread(_read_body, result.quality_body) == ''.join(parts).encode()


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('field', ['text', 'output_index', 'content_index', 'role'])
async def test_duplicate_capture_fields_do_not_change_formal_protocol_result(enabled, field):
    final = json.dumps({'type': 'response.completed', 'response': _response('answer')})
    if field == 'role':
        events = [final.replace('"role": "assistant"', '"role":"assistant","role":"assistant"')]
    elif field == 'text':
        events = ['{"type":"response.output_text.done","text":"answer","text":"answer"}', final]
    else:
        events = ['{"type":"response.output_text.delta","delta":"answer",'
                  + f'"{field}":0,"{field}":0' + '}', final]
    async def respond(_):
        return _sse(*events)
    app = web.Application()
    app.router.add_post('/', respond)
    async with TestServer(app) as server:
        kwargs = {'quality_budget': _native.QualityBudget(4096, 4096)} if enabled else {}
        trial = _native.create_trial('openai-responses', **kwargs)
        try:
            result = await request(trial, {'url': str(server.make_url('/')), 'stream': True})
        finally:
            await trial.close()
    assert result.status == 'succeeded'
    assert result.error is None
    assert result.quality_reason == ('ambiguous_answer' if enabled else None)
    assert result.quality_body is None
