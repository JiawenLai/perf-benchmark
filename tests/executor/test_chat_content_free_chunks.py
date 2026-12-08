"""Golden chat SSE for vLLM #62341 streamed-output counting.

Same chunk shapes as ``tests/benchmarks/test_endpoint_request_func_timing.py``
at ``dcf8158cdc``. Content-free frames are not streamed output. A token that
renders as ``""`` is. A complete stop can succeed without streamed output
and contributes no ITL samples.
"""

import asyncio
import json
from dataclasses import replace
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark import _native
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.metrics.standard.formulas import itl_values
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader
from tests.metrics.test_groups import fact
from tests.runtime.native_support import request as _request


def _sse(payload):
    return f"data: {json.dumps(payload)}\n\n".encode()


def _chunk(delta, *, finish_reason=None):
    choice = {"index": 0, "delta": delta}
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    return _sse({"id": "cmpl-test", "object": "chat.completion.chunk", "choices": [choice]})


def _role_chunk():
    return _chunk({
        "role": "assistant",
        "content": "",
        "reasoning": "",
        "reasoning_content": "",
        "tool_calls": [],
    })


def _empty_chunk():
    return _chunk({})


def _token_chunk(index):
    return _chunk({"content": f"tok{index} "})


def _usage_chunk(n_tokens):
    return _sse({
        "id": "cmpl-test",
        "object": "chat.completion.chunk",
        "choices": [],
        "usage": {
            "prompt_tokens": 7,
            "completion_tokens": n_tokens,
            "total_tokens": 7 + n_tokens,
        },
    })


_DONE = b"data: [DONE]\n\n"


async def _execute(chunks, *, retain=False):
    async def complete(request):
        await request.read()
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b"".join(chunks))
        return response

    app = web.Application()
    app.router.add_post("/", complete)
    async with TestServer(app) as server:
        native = _native.create_trial("openai-chat")
        try:
            return await _request(native, dict(
                url=str(server.make_url("/")), method="POST", connection_scope="trial",
                body_length=0, stream=True, timeout=2, retain=retain,
            ))
        finally:
            await native.close()


@pytest.mark.parametrize(("updates", "expected"), [
    ([{"prompt_tokens": 8, "completion_tokens": 3}, {"prompt_tokens": 5}, {}],
     {"prompt_tokens": 5, "completion_tokens": 3}),
    ([{}, None], {}),
    ([{"prompt_tokens": 4}, {"unrelated": "private"}], {"prompt_tokens": 4}),
    ([{"completion_tokens": 3}, {"prompt_tokens": 0, "completion_tokens": None}],
     {"prompt_tokens": 0, "completion_tokens": 3}),
    ([{"prompt_tokens": "PRIVATE_COUNT", "completion_tokens": -1}], {}),
    ([{"prompt_tokens": 2**63, "completion_tokens": 7}], {"completion_tokens": 7}),
    ([{"prompt_tokens": 1.5, "completion_tokens": False}], {}),
    ([{"prompt_tokens": 2**63 - 1, "completion_tokens": 0}],
     {"prompt_tokens": 2**63 - 1, "completion_tokens": 0}),
])
async def test_chat_merges_valid_usage_fields_across_chunks(updates, expected):
    result = await _execute([_token_chunk(0), *[_sse({"usage": usage}) for usage in updates], _DONE])
    assert result.status == "succeeded"
    assert result.usage == expected


def _assert_itl(value, n_tokens):
    assert value.status == "succeeded", value.error
    assert value.usage["completion_tokens"] == n_tokens
    assert len(value.samples) == n_tokens
    assert len(value.samples) - 1 == n_tokens - 1
    item = replace(
        fact("golden", completion=n_tokens),
        response_samples=tuple(tuple(sample) for sample in value.samples),
        output_event_count=n_tokens,
        output_chars=value.output_chars,
        request_ns=value.started_ns,
        first_ns=value.samples[0][0],
        last_ns=value.samples[-1][0],
        response_completed_ns=value.completed_ns,
    )
    assert len(tuple(itl_values(item))) == n_tokens - 1


async def test_chat_role_chunk_is_not_streamed_output():
    n_tokens = 5
    value = await _execute([
        _role_chunk(),
        *[_token_chunk(i) for i in range(n_tokens)],
        _usage_chunk(n_tokens),
        _DONE,
    ])
    _assert_itl(value, n_tokens)
    assert value.samples[0][1] == len("tok0 ")
    assert all(sample[1] > 0 for sample in value.samples)
    assert all(sample[2] != 0 for sample in value.samples)


async def test_chat_midstream_content_free_chunk_adds_no_interval():
    n_tokens = 3
    value = await _execute([
        _role_chunk(),
        _token_chunk(0),
        _token_chunk(1),
        _empty_chunk(),
        _chunk({"reasoning": ""}),
        _chunk({"reasoning_content": ""}),
        _chunk({"tool_calls": []}),
        _chunk({"function_call": {}}),
        _chunk({}, finish_reason="stop"),
        _token_chunk(2),
        _usage_chunk(n_tokens),
        _DONE,
    ])
    _assert_itl(value, n_tokens)
    assert [sample[1] for sample in value.samples] == [len("tok0 "), len("tok1 "), len("tok2 ")]


async def test_chat_tokenless_stream_without_finish_is_rejected():
    value = await _execute([
        _role_chunk(),
        _empty_chunk(),
        _chunk({"reasoning": ""}),
        _chunk({"tool_calls": []}),
        _usage_chunk(0),
        _DONE,
    ])
    assert value.status == "failed"
    assert value.error == "ProtocolError"
    assert len(value.samples) == 0
    item = replace(
        fact("tokenless", completion=0, status="failed"),
        response_samples=(),
        output_event_count=0,
    )
    assert tuple(itl_values(item)) == ()


@pytest.mark.parametrize("completion", [None, 0, 2])
async def test_empty_chat_stop_does_not_depend_on_usage(completion):
    chunks = [_role_chunk(), _chunk({}, finish_reason="stop")]
    if completion is not None:
        chunks.append(_usage_chunk(completion))
    value = await _execute([*chunks, _DONE])
    assert value.status == "succeeded" and value.error is None
    assert value.finish_reason == "stop" and value.usage.get("completion_tokens") == completion
    assert value.output_chars == 0 and len(value.samples) == 0


@pytest.mark.parametrize(("tail", "error"), [
    ([], "IncompleteResponse"),
    ([_sse({"error": {"code": 500}}), _DONE], "ProtocolError"),
    ([_sse({"object": "error"}), _DONE], "ProtocolError"),
    ([b"data: {invalid}\n\n", _DONE], "ProtocolError"),
])
async def test_empty_chat_stop_does_not_mask_errors(tail, error):
    value = await _execute([_role_chunk(), _chunk({}, finish_reason="stop"), *tail])
    assert value.status == "failed" and value.error == error


async def test_empty_chat_stop_persists_success_without_output_clocks(tmp_path, private_sealing_root):
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps({
        "id": "empty", "token_name": "session", "created": "2026-12-08T00:00:00Z",
        "messages": [{"role": "user", "content": "hi", "token_count": 7}],
    }) + "\n")

    async def complete(request):
        assert (await request.json())["stream"] is True
        chunks = [_role_chunk(), _chunk({}, finish_reason="stop"), _usage_chunk(2), _DONE]
        return web.Response(body=b"".join(chunks), content_type="text/event-stream")

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    async with TestServer(app) as server:
        config = {"pipeline": {
            "loader": {"plugin": "hf-datasets", "settings": {
                "dataset": "json", "split": "train", "data_files": str(source),
                "cache_dir": str(tmp_path / "loader-cache"),
            }},
            "normalization": {"plugin": "openai-messages"},
            "selector": {"plugin": "all"},
            "executor": {"plugin": "openai-chat", "settings": {
                "base_url": str(server.make_url("")).rstrip("/"), "model": "test", "stream": True,
                "max_tokens": 256,
            }},
            "scheduler": {"plugin": "session-closed-loop", "settings": {
                "max_concurrency": 1, "max_active_sessions": 1,
            }},
            "metrics": {"plugin": "standard"},
            "saver": {"plugin": "sqlite", "settings": {"path": str(tmp_path / "empty.sqlite")}},
            "exporter": {},
        }}
        run = await Coordinator().execute(config, base_dir=tmp_path)

    def read_results():
        reader = SQLiteResultReader(Path(run.artifacts["database"]))
        turn, = reader.iter_turn_records(run.id)
        attempt, = reader.iter_attempt_records(run.id)
        points = reader.metric_points(
            run.id, scope="trial", scope_id=turn["trial_id"], window="overall",
            names=("success_rate", "total_completion_tokens"),
        )
        return turn, attempt, points

    turn, attempt, points = await asyncio.to_thread(read_results)
    assert run.status == turn["status"] == attempt["status"] == "succeeded"
    assert turn["error"] is attempt["error"] is None
    assert turn["usage"]["completion_tokens"] == attempt["usage"]["completion_tokens"] == 2
    request = turn["measurements"]["request"]
    assert request["http_status"] == 200 and request["finish_reason"] == "stop"
    assert request["first_output_ns"] is request["last_output_ns"] is None
    assert request["output_event_count"] == request["output_chars"] == 0
    assert turn["metrics"]["e2e"]["availability"] == "available"
    assert turn["metrics"]["ttft"]["unavailable_reason"] == "no_output_events"
    for name in ("tpot", "itl"):
        assert turn["metrics"][name]["unavailable_reason"] == "insufficient_output_events"
    assert points["success_rate"]["statistics"]["value"] == 1.0
    assert points["total_completion_tokens"]["statistics"]["value"] == 2


async def test_chat_empty_string_token_is_counted():
    n_tokens = 3
    value = await _execute([
        _role_chunk(),
        _chunk({"content": ""}),
        _chunk({"content": "a"}),
        _chunk({"content": "b"}),
        _usage_chunk(n_tokens),
        _DONE,
    ])
    _assert_itl(value, n_tokens)
    assert [sample[1] for sample in value.samples] == [0, 1, 1]
    assert value.output_chars == 2
    assert value.samples[0][0] <= value.samples[1][0] <= value.samples[2][0]


async def test_chat_empty_string_only_stream_is_success():
    n_tokens = 3
    value = await _execute([
        *[_chunk({"content": ""}) for _ in range(n_tokens)],
        _usage_chunk(n_tokens),
        _DONE,
    ])
    _assert_itl(value, n_tokens)
    assert [sample[1] for sample in value.samples] == [0, 0, 0]
    assert value.output_chars == 0


async def test_chat_mixed_reasoning_and_empty_tool_call():
    """Content-free prefix, then reasoning, an empty-string token, and a real delta."""
    n_tokens = 5
    value = await _execute([
        _role_chunk(),
        _chunk({"reasoning": ""}),
        _chunk({"reasoning": "think"}),
        _chunk({"content": ""}),
        _chunk({"tool_calls": [{"index": 0, "function": {"name": "", "arguments": ""}}]}),
        _chunk({"reasoning_content": "more"}),
        _chunk({"content": "z"}),
        _usage_chunk(n_tokens),
        _DONE,
    ])
    _assert_itl(value, n_tokens)
    assert [sample[1] for sample in value.samples] == [len("think"), 0, 0, len("more"), 1]
    assert value.samples[0][1] == len("think")


async def test_reasoning_fields_split_across_deltas_keep_events_and_chars():
    """reasoning and reasoning_content strings join across two JSON deltas each."""
    n_events = 4
    value = await _execute([
        _chunk({"reasoning": "你"}),
        _chunk({"reasoning": "好"}),
        _chunk({"reasoning_content": "思"}),
        _chunk({"reasoning_content": "考"}),
        _usage_chunk(n_events),
        _DONE,
    ], retain=True)
    _assert_itl(value, n_events)
    assert [sample[1] for sample in value.samples] == [1, 1, 1, 1]
    assert value.output_chars == 4
    assert json.loads(value.continuation)["reasoning_content"] == "你好思考"
    assert "\ufffd" not in value.continuation.decode()


async def test_tool_argument_shards_are_output_events_in_the_itl_pool():
    """Two non-empty argument deltas assemble, and ITL count is events minus one."""
    n_events = 2
    completion_tokens = 8
    first = '{"q":'
    second = '"hi"}'
    value = await _execute([
        _chunk({"tool_calls": [{
            "index": 0,
            "id": "call-1",
            "type": "function",
            "function": {"name": "lookup", "arguments": first},
        }]}),
        _chunk({"tool_calls": [{
            "index": 0,
            "function": {"arguments": second},
        }]}),
        _usage_chunk(completion_tokens),
        _DONE,
    ], retain=True)
    assert value.status == "succeeded", value.error
    assert value.usage["completion_tokens"] == completion_tokens
    assert len(value.samples) == n_events
    assert [sample[1] for sample in value.samples] == [len("lookup") + len(first), len(second)]
    assert value.output_chars == len("lookup") + len(first) + len(second)
    message = json.loads(value.continuation)
    assert message["tool_calls"][0]["function"]["name"] == "lookup"
    assert message["tool_calls"][0]["function"]["arguments"] == '{"q":"hi"}'
    item = replace(
        fact("tool-shards", completion=completion_tokens),
        response_samples=tuple(tuple(sample) for sample in value.samples),
        output_event_count=n_events,
        output_chars=value.output_chars,
        request_ns=value.started_ns,
        first_ns=value.samples[0][0],
        last_ns=value.samples[-1][0],
        response_completed_ns=value.completed_ns,
    )
    assert len(tuple(itl_values(item))) == n_events - 1
