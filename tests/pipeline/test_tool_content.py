"""dataset.tool_content send stays on the base request path; text converts once."""

from __future__ import annotations

import json
from copy import deepcopy
from io import StringIO
from types import MappingProxyType

from aiohttp import web
from aiohttp.test_utils import TestServer
import pyarrow.parquet as pq
import pytest
from rich.console import Console
from tokenizers import Tokenizer
from tokenizers.decoders import WordPiece as WordPieceDecoder
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace
from transformers import PreTrainedTokenizerFast

from perf_benchmark.core.models import Run, Trial
from perf_benchmark.core.tokenization import ModelTokenizer
from perf_benchmark.corpus.common import read_yaml
from perf_benchmark.corpus.generation import generate
from perf_benchmark.corpus.requests import request_token_ids
from perf_benchmark.pipeline.contracts.executor import AttemptInput, ExecutorTrial
from perf_benchmark.pipeline.contracts.normalization import compact_json_text
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.pipeline.hooks import HookSpec
from perf_benchmark.pipeline.preparation import cache as preparation_cache
from perf_benchmark.pipeline.preparation import tool_content as tool_content_module
from perf_benchmark.pipeline.preparation.streaming import PreparedCorpus
from perf_benchmark.pipeline.preparation.tool_content import (
    convert_request,
    dataset_mode,
    parse_dataset_config,
)
from perf_benchmark.plugins import create_registry
from perf_benchmark.plugins.exporter.console.render import render_report as render_console
from perf_benchmark.plugins.exporter.html.render import render_report as render_html
from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor, validate as validate_chat
from perf_benchmark.plugins.executor.openai_responses import ResponsesExecutor, validate as validate_responses
from perf_benchmark.plugins.metrics.standard.comparison import compare
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader
from perf_benchmark.plugins.executor.openai_completions import (
    OpenAICompletionsExecutor, validate as validate_completions,
)
from perf_benchmark.runtime.http.request import execution_fingerprint, tool_content_record


FIXTURE = {
    "tools": [{"type": "function", "function": {"name": "lookup", "description": "look up a record", "parameters": {}}}],
    "tool_choice": "auto",
    "parallel_tool_calls": True,
    "messages": [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "find"},
        {
            "role": "assistant",
            "content": "looking",
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "lookup", "arguments": "{\"q\":1}"}},
                {"id": "c2", "type": "function", "function": {"name": "search", "arguments": "raw"}},
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "c1",
            "content": [{"type": "text", "text": "part-a"}, {"type": "text", "text": "part-b"}],
        },
        {"role": "tool", "tool_call_id": "c2", "name": "ignored", "content": "second"},
        {"role": "user", "content": "thanks"},
    ],
}

EXPECTED_MESSAGES = [
    {"role": "system", "content": "sys"},
    {"role": "user", "content": "find"},
    {
        "role": "assistant",
        "content": "looking\n[tool_call id=c1 name=lookup]\n{\"q\":1}\n\n[tool_call id=c2 name=search]\nraw",
    },
    {
        "role": "user",
        "content": (
            "[tool_result id=c1 name=lookup]\npart-apart-b\n\n"
            "[tool_result id=c2 name=search]\nsecond\n\nthanks"
        ),
    },
]


class _Lifecycle:
    async def start(self, stage):
        return None

    async def finish(self, *stages, outcome, **details):
        return None


def test_text_fixture_matches_the_locked_format():
    payload, calls, results = convert_request(deepcopy(FIXTURE))
    assert calls == 2 and results == 2
    assert payload == {"messages": EXPECTED_MESSAGES}
    unpaired, _, result_count = convert_request({
        "messages": [{"role": "tool", "tool_call_id": "gone", "content": "x"}],
    })
    assert result_count == 1
    assert unpaired["messages"] == [{"role": "user", "content": "[tool_result id=gone]\nx"}]
    empty, call_count, _ = convert_request({
        "messages": [{
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "c9", "function": {"name": "lookup", "arguments": "{}"}}],
        }],
    })
    assert call_count == 1
    assert empty["messages"][0]["content"] == "[tool_call id=c9 name=lookup]\n{}"


def test_responses_items_follow_the_same_text_rules():
    payload, calls, results = convert_request({
        "tools": [{"type": "function", "name": "lookup"}],
        "tool_choice": "auto",
        "parallel_tool_calls": True,
        "input": [
            {"type": "message", "role": "user", "content": "find"},
            {"type": "function_call", "call_id": "c1", "name": "lookup", "arguments": "{\"q\":1}"},
            {"type": "function_call", "call_id": "c2", "name": "search", "arguments": "raw"},
            {"type": "function_call_output", "call_id": "c1", "output": "done"},
            {"type": "function_call_output", "call_id": "missing", "output": "later"},
        ],
    })
    assert calls == 2 and results == 2
    assert payload == {
        "input": [
            {"type": "message", "role": "user", "content": "find"},
            {
                "type": "message",
                "role": "assistant",
                "content": "[tool_call id=c1 name=lookup]\n{\"q\":1}\n\n[tool_call id=c2 name=search]\nraw",
            },
            {
                "type": "message",
                "role": "user",
                "content": "[tool_result id=c1 name=lookup]\ndone\n\n[tool_result id=missing]\nlater",
            },
        ],
    }


@pytest.mark.parametrize("payload", [
    {"messages": [{"role": "assistant", "tool_calls": [{"id": "c1", "function": {"arguments": "{}"}}]}]},
    {"messages": [{"role": "assistant", "tool_calls": [{"function": {"name": "lookup", "arguments": "{}"}}]}]},
    {"messages": [{"role": "assistant", "tool_calls": [{"id": "c1", "function": {"name": "lookup", "arguments": {}}}]}]},
    {"messages": [{"role": "tool", "content": "x"}]},
    {"input": [{"type": "function_call", "call_id": "c1", "arguments": "{}"}]},
])
def test_missing_required_tool_fields_raise(payload):
    with pytest.raises(ValueError):
        convert_request(payload)


def test_dataset_mode_rejects_unknown_values():
    assert dataset_mode({}) == "send"
    original = {"dataset": {"tool_content": "text"}, "pipeline": {"executor": {"settings": {
        "extra_body": {"tools": [1], "tool_choice": "auto", "parallel_tool_calls": True, "temperature": 0},
    }}}}
    config = deepcopy(original)
    parsed, mode = parse_dataset_config(config)
    assert mode == "text"
    assert config == original
    assert parsed is not config
    assert parsed["pipeline"]["executor"]["settings"]["extra_body"] == {"temperature": 0}
    send_config = {"dataset": {"tool_content": "send"}}
    same, send_mode = parse_dataset_config(send_config)
    assert send_mode == "send" and same is send_config
    with pytest.raises(ValueError, match="send or text"):
        dataset_mode({"dataset": {"tool_content": "drop"}})
    with pytest.raises(ValueError, match="unknown dataset"):
        dataset_mode({"dataset": {"limit": 1}})


def test_old_base_send_stays_comparable_and_text_does_not():
    """(a) a pre-option result has no tool_content key and matches send.
    (b) text is not in that group.
    """
    old = _Reader({"conditions": {
        "source_identity": {"status": "observed", "value": "same"},
    }})
    send = _Reader({"conditions": {
        "tool_content": {"status": "observed", "value": "send"},
        "source_identity": {"status": "observed", "value": "same"},
    }})
    text = _Reader({"conditions": {
        "tool_content": {"status": "observed", "value": "text"},
        "source_identity": {"status": "observed", "value": "same"},
    }})
    spec = {"metrics": [{"metric": "ttft"}]}
    paired = compare(old, send, spec)
    assert paired["directly_comparable"] is True
    tool_rows = [row for row in paired["conditions"] if row["condition"] == "tool_content"]
    assert tool_rows and tool_rows[0]["changed"] is False
    assert tool_rows[0]["baseline"]["value"] == "send"
    assert tool_rows[0]["candidate"]["value"] == "send"
    split = compare(send, text, spec)
    assert split["directly_comparable"] is False
    changed = {row["condition"]: row["changed"] for row in split["conditions"]}
    assert changed["tool_content"] is True
    assert compare(send, send, spec)["directly_comparable"] is True


class _Reader:
    def __init__(self, evidence):
        self.evidence = evidence

    def run_ids(self):
        return ("run",)

    def measurements(self, *args, **kwargs):
        return {"evidence": self.evidence}

    def trials(self, run_id):
        return ({
            "trial_id": "t",
            "metadata": {},
            "parameters": {"request_parameters": {}},
            "load_profile": {},
            "validity": {"execution_status": "succeeded", "status": "pass"},
        },)

    def metric_points(self, *args, **kwargs):
        return {"ttft": {
            "availability": "available", "statistics": {"p99": 1.0},
            "formula_version": 1, "unit": "s",
        }}


def _row(identity="turn-1"):
    return {
        "id": identity,
        "token_name": identity,
        "created": "2026-01-01T00:00:00+00:00",
        "messages": FIXTURE["messages"],
        "tools": FIXTURE["tools"],
        "tool_choice": FIXTURE["tool_choice"],
        "parallel_tool_calls": True,
        "response_body_content": "ok",
    }


async def _prepare(tmp_path, tokenizer_path, run_context, monkeypatch, rows, mode, *, plugin="openai-messages", settings=None, selector="all", rewrite=True):
    monkeypatch.setattr(preparation_cache, "cache_root", lambda: tmp_path / f"cache-{mode}-{plugin}")
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    source = tmp_path / f"{mode}-{plugin}.jsonl"
    if rewrite:
        source.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    run = Run(name=mode)
    ctx = run_context("loader", run=run)
    registry = create_registry()
    ctx.bindings = MappingProxyType({
        "loader": registry.bind("loader", "hf-datasets", {
            "dataset": "json", "split": "train", "data_files": [str(source)],
            "cache_dir": str(tmp_path / f"hf-{mode}-{plugin}"), "batch_rows": 8,
        }),
        "normalization": registry.bind("normalization", plugin, {
            "tokenizer_path": str(tokenizer_path), **(settings or {}),
        }),
        "selector": registry.bind("selector", selector, {} if selector == "all" else {
            "input_tokens_gt": 0, "output_tokens_lt": 1000, "limit": 10,
        }),
    })
    ctx.tool_content = mode
    corpus = PreparedCorpus(ctx.payloads)
    await corpus.prepare(run, ctx, _Lifecycle())
    return run, ctx, corpus


def _payload(ctx, turn):
    with ctx.payloads.view(turn.request_payload_ref) as view:
        return json.loads(bytes(view))


def test_send_never_calls_conversion_and_text_keeps_exact_payload(tmp_path, tokenizer_path, run_context, monkeypatch):
    before = tool_content_module.conversions

    async def scenario():
        send_run, send_ctx, send_corpus = await _prepare(
            tmp_path, tokenizer_path, run_context, monkeypatch, [_row()], "send",
        )
        assert tool_content_module.conversions == before
        send_turn = send_corpus.materialize_sessions(Trial(id="send"))[0].turns[0]
        send_body = _payload(send_ctx, send_turn)
        assert send_body["tools"] == FIXTURE["tools"]
        assert send_body["tool_choice"] == "auto"
        assert send_body["messages"][2]["tool_calls"][0]["id"] == "c1"
        assert send_run.metadata.get("tool_content") is None

        text_run, text_ctx, text_corpus = await _prepare(
            tmp_path, tokenizer_path, run_context, monkeypatch, [_row()], "text",
        )
        assert tool_content_module.conversions > before
        prepared_calls = tool_content_module.conversions
        turn = text_corpus.materialize_sessions(Trial(id="text"))[0].turns[0]
        body = _payload(text_ctx, turn)
        assert body == {"messages": EXPECTED_MESSAGES}
        assert "tools" not in body and "tool_calls" not in json.dumps(body)
        tokenizer = ModelTokenizer(str(tokenizer_path), base_dir=tmp_path)
        reencoded = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        assert reencoded == compact_json_text(body)
        encoded = tokenizer.count_batch([reencoded])[0]
        assert turn.metadata["tool_content_text_input_tokens"] == encoded
        assert turn.estimated_input_tokens == encoded
        send_tokens = tokenizer.count_batch([compact_json_text(send_body)])[0]
        assert turn.metadata["tool_content_send_input_tokens"] == send_tokens
        assert turn.metadata["tool_content_input_token_delta"] == send_tokens - encoded
        assert text_run.counts["converted_tool_calls"] == 2
        assert text_run.counts["converted_tool_results"] == 2
        assert (
            text_run.counts["tool_content_send_input_tokens"] - text_run.counts["tool_content_text_input_tokens"]
        ) == send_tokens - encoded
        session = text_corpus.materialize_sessions(Trial(id="marked"))[0]
        assert session.metadata["tool_content"] == "text"
        assert session.metadata["converted_tool_calls"] == 2
        assert tool_content_module.conversions == prepared_calls
        await send_corpus.close()
        await text_corpus.close()

    import asyncio
    asyncio.run(scenario())


def test_second_text_preparation_hits_cache_without_converting(tmp_path, tokenizer_path, run_context, monkeypatch):
    import asyncio

    async def scenario():
        first_run, _, first = await _prepare(tmp_path, tokenizer_path, run_context, monkeypatch, [_row()], "text")
        assert first_run.metadata["preparation_cache"] == {"hit": False}
        marked = tool_content_module.conversions
        second_run, _, second = await _prepare(
            tmp_path, tokenizer_path, run_context, monkeypatch, [_row()], "text", rewrite=False,
        )
        assert second_run.metadata["preparation_cache"] == {"hit": True}
        assert tool_content_module.conversions == marked
        assert second_run.counts["converted_tool_calls"] == 2
        await first.close()
        await second.close()

    asyncio.run(scenario())


def test_bfcl_text_is_rejected_and_send_keeps_tools(tmp_path, tokenizer_path, run_context, monkeypatch):
    import asyncio
    row = {
        "id": "simple_0",
        "question": [[{"role": "user", "content": "Find the area"}]],
        "function": [{
            "name": "calculate_triangle_area",
            "description": "Calculate the area of a triangle.",
            "parameters": {"type": "dict", "properties": {"base": {"type": "integer", "description": "Base."}}, "required": ["base"]},
        }],
    }

    async def scenario():
        with pytest.raises(ValueError, match="bfcl: 该数据集以工具调用为核心，请用 tool_content=send"):
            await _prepare(
                tmp_path, tokenizer_path, run_context, monkeypatch, [row], "text",
                plugin="bfcl", settings={"subset": "simple"},
            )
        run, ctx, corpus = await _prepare(
            tmp_path, tokenizer_path, run_context, monkeypatch, [row], "send",
            plugin="bfcl", settings={"subset": "simple"},
        )
        body = _payload(ctx, corpus.materialize_sessions(Trial(id="bfcl"))[0].turns[0])
        assert body["tools"][0]["function"]["name"] == "calculate_triangle_area"
        assert run.counts.get("converted_tool_calls") is None
        await corpus.close()

    asyncio.run(scenario())


def test_responses_snapshot_contains_no_function_items(tmp_path, tokenizer_path, run_context, monkeypatch):
    import asyncio
    row = {
        "id": "resp-1",
        "input": [
            {"type": "message", "role": "user", "content": "find"},
            {"type": "function_call", "call_id": "c1", "name": "lookup", "arguments": "{\"q\":1}"},
            {"type": "function_call_output", "call_id": "c1", "output": "done"},
        ],
        "tools": [{"type": "function", "name": "lookup", "parameters": {"type": "object"}}],
    }

    async def scenario():
        _, ctx, corpus = await _prepare(
            tmp_path, tokenizer_path, run_context, monkeypatch, [row], "text", plugin="openai-responses",
        )
        session = corpus.materialize_sessions(Trial(id="responses"))[0]
        stored = _payload(ctx, session.turns[0])
        assert stored["input"][1]["role"] == "assistant"
        assert "function_call" not in json.dumps(stored)
        assert "tools" not in stored
        plugin = ResponsesExecutor(validate_responses({
            "base_url": "http://127.0.0.1:9", "model": "m", "stream": False,
            "extra_body": {"temperature": 0},
        }))
        attempt = AttemptInput.capture(session, session.turns[0], {}, attempt=1, payloads=ctx.payloads)
        spec = plugin.build_request(attempt, plugin.settings_for_trial(ExecutorTrial("responses")))
        body = await spec.build_body(spec)
        raw = b"".join(bytes(segment) for segment in body.segments)
        body.release()
        parsed = json.loads(raw)
        assert parsed["input"][1]["content"].startswith("[tool_call id=c1 name=lookup]")
        assert "function_call" not in raw.decode()
        assert "tools" not in parsed
        assert parsed["temperature"] == 0
        record = tool_content_record(session.metadata)
        assert record == {
            "tool_content": "text",
            "converted_tool_calls": 1,
            "converted_tool_results": 1,
        }
        assert spec.request_facts.metadata["tool_content"] == "text"
        assert spec.request_facts.metadata["converted_tool_calls"] == 1
        assert spec.request_facts.metadata["converted_tool_results"] == 1
        assert spec.request_facts.metadata["execution_fingerprint"] == execution_fingerprint(
            spec.url, spec.parameters, cache_salt_enabled=False, tool_content=record,
        )
        await corpus.close()

    asyncio.run(scenario())


def test_send_chat_fingerprint_matches_the_base_payload():
    import asyncio
    from perf_benchmark.core.models import Session, Turn
    from perf_benchmark.pipeline.preparation.payloads import BlobStore

    async def scenario():
        payloads = BlobStore()
        snapshot = {"messages": [{"role": "user", "content": "hi"}], "tools": [{"type": "function", "function": {"name": "lookup"}}]}
        encoded = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode()
        turn = Turn(id="turn", request_payload_ref=payloads.append(encoded), requested_output_tokens=4)
        payloads.seal()
        session = Session(id="session", turns=[turn])
        session.link()
        plugin = OpenAIChatExecutor(validate_chat({
            "base_url": "http://127.0.0.1:9", "model": "m", "stream": True, "max_tokens": 4,
        }))
        attempt = AttemptInput.capture(session, turn, {}, attempt=1, payloads=payloads)
        before = tool_content_module.conversions
        spec = plugin.build_request(attempt, plugin.settings)
        body = await spec.build_body(spec)
        raw = b"".join(bytes(segment) for segment in body.segments)
        body.release()
        parameters = {"model": "m", "max_tokens": 4, "stream": True, "stream_options": {"include_usage": True}}
        prefix = json.dumps(parameters, ensure_ascii=False, separators=(",", ":")).encode()
        assert raw == prefix[:-1] + b"," + encoded[1:]
        assert tool_content_module.conversions == before
        assert spec.request_facts.metadata["execution_fingerprint"] == execution_fingerprint(
            spec.url, spec.parameters, cache_salt_enabled=False,
        )
        assert "tool_content" not in spec.request_facts.metadata
        payloads.close()

    asyncio.run(scenario())


# Bodies captured from base 3850ffdb with the snapshots in the test below.
BASE_RESPONSES_SEND_BODY = (
    b'{"input":[{"type":"message","role":"user","content":"hi"}],'
    b'"tools":[{"type":"function","name":"lookup"}],"tool_choice":"auto",'
    b'"model":"m","stream":false,"store":false,"temperature":0}'
)
BASE_COMPLETIONS_SEND_BODY = (
    b'{"model":"m","stream":true,"max_tokens":4,"ignore_eos":true,'
    b'"stream_options":{"include_usage":true},"prompt":"hello",'
    b'"tools":[{"type":"function","function":{"name":"lookup"}}]}'
)


def test_send_responses_and_completions_bodies_match_base():
    import asyncio
    from perf_benchmark.core.models import Session, Turn
    from perf_benchmark.pipeline.preparation.payloads import BlobStore

    async def scenario():
        payloads = BlobStore()
        responses_snapshot = {
            "input": [{"type": "message", "role": "user", "content": "hi"}],
            "tools": [{"type": "function", "name": "lookup"}],
            "tool_choice": "auto",
        }
        completions_snapshot = {
            "prompt": "hello",
            "tools": [{"type": "function", "function": {"name": "lookup"}}],
        }
        responses_turn = Turn(
            id="responses",
            request_payload_ref=payloads.append(json.dumps(
                responses_snapshot, ensure_ascii=False, separators=(",", ":"),
            ).encode()),
            input_kind="responses",
        )
        completions_turn = Turn(
            id="completions",
            request_payload_ref=payloads.append(json.dumps(
                completions_snapshot, ensure_ascii=False, separators=(",", ":"),
            ).encode()),
            input_kind="completion",
            requested_output_tokens=4,
        )
        payloads.seal()
        session = Session(id="session", turns=[responses_turn, completions_turn])
        session.link()
        before = tool_content_module.conversions
        responses = ResponsesExecutor(validate_responses({
            "base_url": "http://127.0.0.1:9", "model": "m", "stream": False,
            "extra_body": {"temperature": 0},
        }))
        completions = OpenAICompletionsExecutor(validate_completions({
            "base_url": "http://127.0.0.1:9", "model": "m", "stream": True,
        }))
        responses_attempt = AttemptInput.capture(session, responses_turn, {}, attempt=1, payloads=payloads)
        completions_attempt = AttemptInput.capture(session, completions_turn, {}, attempt=1, payloads=payloads)
        responses_spec = responses.build_request(
            responses_attempt, responses.settings_for_trial(ExecutorTrial("responses")),
        )
        completions_spec = completions.build_request(
            completions_attempt, completions.settings_for_trial(ExecutorTrial("completions")),
        )
        responses_body = await responses_spec.build_body(responses_spec)
        completions_body = await completions_spec.build_body(completions_spec)
        responses_raw = b"".join(bytes(segment) for segment in responses_body.segments)
        completions_raw = b"".join(bytes(segment) for segment in completions_body.segments)
        responses_body.release()
        completions_body.release()
        assert responses_raw == BASE_RESPONSES_SEND_BODY
        assert completions_raw == BASE_COMPLETIONS_SEND_BODY
        assert b'"tools"' in responses_raw and b'"tools"' in completions_raw
        assert tool_content_module.conversions == before
        assert "tool_content" not in responses_spec.request_facts.metadata
        assert "tool_content" not in completions_spec.request_facts.metadata
        assert "execution_fingerprint" not in responses_spec.request_facts.metadata
        assert "execution_fingerprint" not in completions_spec.request_facts.metadata
        payloads.close()

    asyncio.run(scenario())


def _config(source, base_url, database, mode, *, extra_body, normalization="openai-messages", normalization_settings=None):
    return {
        "name": f"tool-{mode}",
        "dataset": {"tool_content": mode},
        "logging": {"level": "WARNING", "stream": "stderr"},
        "pipeline": {
            "loader": {"plugin": "hf-datasets", "settings": {
                "dataset": "json", "data_files": [str(source)], "split": "train", "batch_rows": 8,
            }},
            "normalization": {"plugin": normalization, "settings": normalization_settings or {}},
            "selector": {"plugin": "all", "settings": {}},
            "executor": {"plugin": "openai-chat", "settings": {
                "base_url": base_url, "model": "mock", "max_tokens": 4, "stream": True,
                "extra_body": extra_body,
            }},
            "scheduler": {"plugin": "turn-closed-loop", "settings": {
                "max_concurrency": 1, "stop": {"session_count": 1}, "on_exhausted": "error",
            }},
            "metrics": {"plugin": "standard", "settings": {"memory_limit": "64MB"}},
            "saver": {"plugin": "sqlite", "settings": {"path": str(database)}},
            "exporter": {},
        },
        "hooks": {"events": {"trial.before_start": [{"hook": "inject"}]}},
    }


async def _server(received):
    async def complete(request):
        received.append(await request.json())
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n')
        await response.write(
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
            b'"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7}}\n\n'
        )
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    return server


class _Inject:
    async def handle(self, event, payload, ctx):
        payload["request_parameters"] = {
            "tools": [{"type": "function", "function": {"name": "injected"}}],
            "tool_choice": "none",
            "parallel_tool_calls": False,
            "temperature": 0,
        }
        return payload


def _forbid_tools(body):
    encoded = json.dumps(body)
    for key in ("tools", "tool_choice", "parallel_tool_calls", "tool_calls", "function_call"):
        assert key not in body
        assert f'"{key}"' not in encoded
    assert '"role": "tool"' not in encoded and '"role":"tool"' not in encoded


async def test_text_wire_body_drops_dataset_and_injected_tools(tmp_path, tokenizer_path, monkeypatch):
    monkeypatch.setattr(preparation_cache, "cache_root", lambda: tmp_path / "wire-cache")
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    source = tmp_path / "rows.jsonl"
    source.write_text(json.dumps(_row()) + "\n", encoding="utf-8")
    received = []
    server = await _server(received)
    calls = []
    original = tool_content_module.convert_request

    def wrapped(request):
        calls.append("convert")
        return original(request)

    monkeypatch.setattr(tool_content_module, "convert_request", wrapped)
    try:
        coordinator = Coordinator()
        coordinator.hook_registry.register(HookSpec("inject", lambda settings: _Inject(), "test"))
        config = _config(
            source, str(server.make_url("")).rstrip("/"), tmp_path / "text.db", "text",
            extra_body={"tools": [{"type": "function", "function": {"name": "from-extra"}}], "tool_choice": "required",
                        "parallel_tool_calls": True, "top_p": 1},
            normalization_settings={"tokenizer_path": str(tokenizer_path)},
        )
        run = await coordinator.execute(config, base_dir=tmp_path, evidence={"conditions": {}})
    finally:
        await server.close()
    assert run.status == "succeeded"
    assert calls == ["convert"]
    _forbid_tools(received[0])
    assert received[0]["messages"] == EXPECTED_MESSAGES
    assert received[0]["temperature"] == 0
    assert received[0]["top_p"] == 1
    assert run.metadata["tool_content"] == "text"
    assert run.metadata["converted_tool_calls"] == 2
    assert run.metadata["converted_tool_results"] == 2
    assert "tool_content_input_token_delta" in run.metadata
    reader = SQLiteResultReader(tmp_path / "text.db")
    measurement = reader.measurements(run.id, scope="run", scope_id=run.id)["tool_content"]
    assert measurement["mode"] == "text"
    assert measurement["comparable_with_send"] is False
    turn = next(reader.iter_turn_records(run.id))
    assert turn["metadata"]["tool_content"] == "text"
    assert turn["metadata"]["converted_tool_calls"] == 2
    assert "execution_fingerprint" in turn["metadata"]
    assert turn["metadata"]["tool_content_input_token_delta"] == run.metadata["tool_content_input_token_delta"]
    evidence = reader.measurements(run.id, scope="run", scope_id=run.id)["evidence"]
    assert evidence["conditions"]["tool_content"] == {"status": "observed", "value": "text"}
    console = Console(file=StringIO(), force_terminal=False, width=120)
    render_console(console, run.id, reader)
    assert "tool_content=text" in console.file.getvalue()
    assert "not comparable with tool_content=send" in console.file.getvalue()
    report = tmp_path / "report.html"
    render_html(run.id, reader, report)
    page = report.read_text(encoding="utf-8")
    assert "tool_content=text" in page
    assert "不能与 tool_content=send" in page

    marked = len(calls)
    server = await _server(received)
    try:
        again = Coordinator()
        again.hook_registry.register(HookSpec("inject", lambda settings: _Inject(), "test"))
        second_config = deepcopy(config)
        second_config["pipeline"]["saver"]["settings"] = {"path": str(tmp_path / "text-again.db")}
        second = await again.execute(second_config, base_dir=tmp_path)
    finally:
        await server.close()
    assert second.metadata["preparation_cache"]["hit"] is True
    assert len(calls) == marked


async def test_send_wire_body_keeps_tools_and_skips_conversion(tmp_path, tokenizer_path, monkeypatch):
    monkeypatch.setattr(preparation_cache, "cache_root", lambda: tmp_path / "send-cache")
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    source = tmp_path / "plain.jsonl"
    source.write_text(json.dumps({
        "id": "plain", "token_name": "plain", "created": "2026-01-01T00:00:00+00:00",
        "messages": [{"role": "user", "content": "hello"}],
    }) + "\n", encoding="utf-8")
    received = []
    server = await _server(received)
    calls = []
    monkeypatch.setattr(tool_content_module, "convert_request", lambda request: calls.append(request))
    coordinator = Coordinator()
    coordinator.hook_registry.register(HookSpec("inject", lambda settings: _Inject(), "test"))
    config = _config(
        source, str(server.make_url("")).rstrip("/"), tmp_path / "send.db", "send",
        extra_body={"top_p": 1},
        normalization_settings={"tokenizer_path": str(tokenizer_path)},
    )
    try:
        run = await coordinator.execute(config, base_dir=tmp_path, evidence={"conditions": {}})
    finally:
        await server.close()
    assert calls == []
    assert run.status == "succeeded"
    assert received[0]["tools"] == [{"type": "function", "function": {"name": "injected"}}]
    assert received[0]["tool_choice"] == "none"
    assert received[0]["parallel_tool_calls"] is False
    assert received[0]["messages"] == [{"role": "user", "content": "hello"}]
    assert run.metadata["tool_content"] == "send"
    reader = SQLiteResultReader(tmp_path / "send.db")
    assert reader.measurements(run.id, scope="run", scope_id=run.id)["tool_content"]["mode"] == "send"
    assert "tool_content" not in reader.measurements(run.id, scope="run", scope_id=run.id)["evidence"]["conditions"]
    turn = next(reader.iter_turn_records(run.id))
    assert "tool_content" not in turn["metadata"]
    console = Console(file=StringIO(), force_terminal=False, width=120)
    render_console(console, run.id, reader)
    assert "tool_content=text" not in console.file.getvalue()
    report = tmp_path / "send.html"
    render_html(run.id, reader, report)
    assert "tool_content=text" not in report.read_text(encoding="utf-8")


def _chat_model(tmp_path):
    path = tmp_path / "model"
    words = ["[UNK]", "<s>", "</s>", "system", "user", "assistant", "tool", "a", "b", "c", "d"]
    backend = Tokenizer(WordLevel({word: index for index, word in enumerate(words)}, unk_token="[UNK]"))
    backend.pre_tokenizer = Whitespace()
    backend.decoder = WordPieceDecoder(prefix="##", cleanup=False)
    tokenizer = PreTrainedTokenizerFast(
        tokenizer_object=backend, unk_token="[UNK]", bos_token="<s>", eos_token="</s>", model_max_length=4096,
    )
    tokenizer.chat_template = (
        "{% if tools %}{{ tools | tojson }} {% endif %}"
        "{% for message in messages %}{{ message['role'] }} {{ message['content'] or '' }} "
        "{% if message.get('tool_calls') %}{{ message['tool_calls'] | tojson }} {% endif %}{% endfor %}"
        "{% if add_generation_prompt %}assistant{% endif %}"
    )
    tokenizer.save_pretrained(path)
    return {"path": str(path), "context_tokens": 4096}


def test_corpus_text_rewrites_rows_and_send_manifest_stays_plain(tmp_path):
    model = _chat_model(tmp_path)
    recipe = {
        "model": model, "mode": "random", "sessions": 1, "seed": 3,
        "lengths": [{"turns": [{"input_tokens": 160, "output_tokens": 4}]}],
        "scenarios": [{
            "tools": [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}],
            "tool_choice": "auto",
            "history": [
                {"role": "user", "content": "a"},
                {"role": "assistant", "content": None, "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "lookup", "arguments": "{\"q\": 1}"}},
                ]},
                {"role": "tool", "tool_call_id": "c1", "content": "b"},
            ],
            "user": [{"prefix": "a ", "suffix": " b"}],
        }],
    }
    tokenizer = ModelTokenizer(model["path"], base_dir=tmp_path)
    send_dir, text_dir = tmp_path / "send", tmp_path / "text"
    send_dir.mkdir()
    text_dir.mkdir()
    before = tool_content_module.conversions
    send_manifest = generate(deepcopy(recipe), tokenizer, send_dir)
    assert tool_content_module.conversions == before
    assert "tool_content" not in send_manifest
    text_recipe = {**recipe, "dataset": {"tool_content": "text"}}
    text_manifest = generate(deepcopy(text_recipe), tokenizer, text_dir)
    assert text_manifest["tool_content"]["mode"] == "text"
    assert text_manifest["tool_content"]["converted_tool_calls"] >= 1
    assert text_manifest["tool_content"]["converted_tool_results"] >= 1
    rows = pq.read_table(text_dir / "data.parquet").to_pylist()
    assert rows
    for row in rows:
        messages = json.loads(row["messages"])
        assert row["tools"] is None and row["tool_choice"] is None
        assert all(message["role"] != "tool" and "tool_calls" not in message for message in messages)
        request = {"messages": messages}
        assert row["input_tokens"] == len(request_token_ids(tokenizer, request))
    send_rows = pq.read_table(send_dir / "data.parquet").to_pylist()
    assert json.loads(send_rows[0]["tools"])[0]["function"]["name"] == "lookup"
    assert read_yaml(send_dir / "manifest.yaml").keys() == send_manifest.keys()
