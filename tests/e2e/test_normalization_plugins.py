from __future__ import annotations

import json

from aiohttp import web
from aiohttp.test_utils import TestServer

from perf_benchmark.pipeline.coordinator import Coordinator


def _config(
    source,
    normalization,
    normalization_settings,
    base_url,
    database,
):
    return {
        "name": f"e2e-{normalization}",
        "logging": {"level": "WARNING", "stream": "stderr"},
        "streaming": {
            "reader_batch_rows": 2,
            "target_batch_bytes": "16KiB",
            "max_batch_bytes": "64KiB",
            "prefetch_batches": 1,
            "memory_limit": "64MB",
        },
        "pipeline": {
            "loader": {
                "plugin": "hf-datasets",
                "settings": {
                    "dataset": "json",
                    "data_files": [str(source)],
                    "split": "train",
                },
            },
            "normalization": {
                "plugin": normalization,
                "settings": normalization_settings,
            },
            "selector": {
                "plugin": "token-length",
                "settings": {
                    "input_tokens_gt": 0,
                    "output_tokens_lt": 1000,
                    "limit": 1,
                },
            },
            "executor": {
                "plugin": "openai-chat",
                "settings": {"base_url": base_url, "model": "mock"},
            },
            "scheduler": {
                "plugin": "closed-loop",
                "settings": {"concurrency": 1},
            },
            "metrics": {"plugin": "standard", "settings": {}},
            "saver": {"plugin": "sqlite", "settings": {"path": str(database)}},
            "exporter": {"plugin": "console", "settings": {}},
        },
    }


async def _mock_server(requests):
    async def complete(request):
        requests.append(await request.json())
        answer = f"measured-{len(requests)}"
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(
            f'data: {{"choices":[{{"delta":{{"content":"{answer}"}}}}]}}\n\n'.encode()
        )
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


def _write(path, record):
    path.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")


async def test_gsm8k_mock_openai_e2e(tmp_path, tokenizer_path) -> None:
    source = tmp_path / "gsm8k.jsonl"
    _write(source, {"question": "What is two plus two?", "answer": "4"})
    requests = []
    server = await _mock_server(requests)
    try:
        run = await Coordinator().execute(_config(
            source,
            "gsm8k",
            {"tokenizer_path": str(tokenizer_path)},
            str(server.make_url("")).rstrip("/"),
            tmp_path / "gsm8k.db",
        ), base_dir=tmp_path)
    finally:
        await server.close()
    assert run.status == "succeeded"
    assert "\\boxed{}" in requests[0]["messages"][0]["content"]


async def test_sharegpt_recorded_and_live_mock_openai_e2e(
    tmp_path,
    tokenizer_path,
) -> None:
    source = tmp_path / "sharegpt.jsonl"
    _write(source, {
        "id": "conversation",
        "conversations": [
            {"from": "human", "value": "first"},
            {"from": "gpt", "value": "recorded-first"},
            {"from": "human", "value": "second"},
            {"from": "gpt", "value": "recorded-second"},
        ],
    })
    recorded_requests = []
    server = await _mock_server(recorded_requests)
    try:
        recorded = await Coordinator().execute(_config(
            source,
            "sharegpt",
            {"tokenizer_path": str(tokenizer_path), "multi_turn": True},
            str(server.make_url("")).rstrip("/"),
            tmp_path / "sharegpt-recorded.db",
        ), base_dir=tmp_path)
    finally:
        await server.close()
    assert recorded.status == "succeeded"
    assert recorded_requests[1]["messages"][1]["content"] == "recorded-first"

    live_requests = []
    server = await _mock_server(live_requests)
    try:
        live = await Coordinator().execute(_config(
            source,
            "sharegpt",
            {
                "tokenizer_path": str(tokenizer_path),
                "multi_turn": True,
                "live_continuation": True,
            },
            str(server.make_url("")).rstrip("/"),
            tmp_path / "sharegpt-live.db",
        ), base_dir=tmp_path)
    finally:
        await server.close()
    assert live.status == "succeeded"
    assert live_requests[1]["messages"][1]["content"] == "measured-1"


async def test_openai_messages_snapshot_mock_openai_e2e(tmp_path) -> None:
    source = tmp_path / "messages.jsonl"
    _write(source, {
        "id": "request",
        "token_name": "source-session",
        "created": "2026-08-31T12:00:00Z",
        "messages": [{"role": "system", "content": "system"}, {
            "role": "user", "content": "use the tool",
        }],
        "tools": [{
            "type": "function",
            "function": {"name": "lookup", "parameters": {"type": "object"}},
        }],
        "tool_choice": "auto",
        "usage": {"prompt_tokens": 11, "completion_tokens": 7},
    })
    requests = []
    server = await _mock_server(requests)
    try:
        run = await Coordinator().execute(_config(
            source,
            "openai-messages",
            {},
            str(server.make_url("")).rstrip("/"),
            tmp_path / "messages.db",
        ), base_dir=tmp_path)
    finally:
        await server.close()
    assert run.status == "succeeded"
    assert requests[0]["messages"][0]["role"] == "system"
    assert requests[0]["tools"][0]["function"]["name"] == "lookup"
    assert requests[0]["tool_choice"] == "auto"
