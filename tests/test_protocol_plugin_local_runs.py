from __future__ import annotations

import json
import sqlite3
import wave
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web

from perf_benchmark.application.run.benchmark import run_benchmark
from perf_benchmark.config.benchmark_definition import compile_mapping
from perf_benchmark.plugins import register
from perf_benchmark.plugins.host.catalog import IndependentPluginCatalog


REQUIRED_PROTOCOL_PLUGINS = frozenset(
    {
        "openai-chat",
        "openai-completions",
        "openai-embeddings",
        "openai-rerank",
        "openai-audio",
        "openai-responses",
        "openai-multimodal",
        "mistral-chat",
        "kts",
        "mindie",
    }
)

PRIVATE_PROTOCOL_COMPONENTS = frozenset(
    {
        "request-headers",
        "timeout",
        "first-output",
        "request-middleware",
        "response-observer",
        "protocol-diagnostics",
        "api-key-selector",
    }
)


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


def _installed_protocol_plugins() -> set[str]:
    return {
        item["plugin"]
        for item in _catalog().installed()
        if "protocol" in item["provides"]
        and str(item["source"]).startswith("perf_benchmark.plugins.protocol.")
    }


def _chat_record(*, multimodal: bool = False) -> dict[str, object]:
    content: object = (
        [
            {"type": "text", "text": "describe"},
            {
                "type": "image_url",
                "image_url": {
                    "url": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB"
                },
            },
        ]
        if multimodal
        else "hello"
    )
    return {
        "id": "request-1",
        "messages": [{"role": "user", "content": content}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        "token_name": "user-1",
        "created": "2026-08-20T00:00:00Z",
    }


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> Path:
    path.write_text(
        "".join(json.dumps(row) + "\n" for row in rows),
        encoding="utf-8",
    )
    return path


def _wav_bytes(path: Path) -> bytes:
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(8000)
        stream.writeframes(b"\0\0" * 8)
    return path.read_bytes()


def _definition(
    tmp_path: Path,
    *,
    protocol: str,
    dataset_plugin: str,
    dataset_path: Path,
    base_url: str,
    stream: bool,
    protocol_config: dict[str, object] | None = None,
) -> dict[str, object]:
    config = {
        "base_url": base_url,
        "model": "local-model",
        "stream": stream,
        **(protocol_config or {}),
    }
    return {
        "benchmark": {
            "seed": 41,
            "fact_store": {"database": str(tmp_path / f"{protocol}.sqlite")},
        },
        "activations": [
            {
                "name": "corpus-under-test",
                "plugin": dataset_plugin,
                "config": {"path": str(dataset_path)},
            },
            {"name": "selection-under-test", "plugin": "selection"},
            {
                "name": "load-under-test",
                "plugin": "fixed-concurrency",
                "config": {
                    "concurrency": 1,
                    "measured_candidates_count": 1,
                    "warmup": {"kind": "disabled"},
                },
            },
            {
                "name": "api-under-test",
                "plugin": protocol,
                "config": config,
            },
        ],
    }


@asynccontextmanager
async def _stub_server(routes: dict[str, object]):
    app = web.Application()
    for path, handler in routes.items():
        app.router.add_post(path, handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


async def _chat_handler(_request: web.Request) -> web.Response:
    return web.json_response(
        {
            "choices": [{"message": {"role": "assistant", "content": "ok"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }
    )


async def _completions_handler(_request: web.Request) -> web.Response:
    return web.json_response(
        {
            "choices": [{"text": "ok"}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 1},
        }
    )


async def _embeddings_handler(_request: web.Request) -> web.Response:
    return web.json_response(
        {
            "data": [{"embedding": [0.1, 0.2]}],
            "usage": {"prompt_tokens": 3, "total_tokens": 3},
        }
    )


async def _rerank_handler(_request: web.Request) -> web.Response:
    return web.json_response(
        {
            "results": [{"index": 0, "relevance_score": 0.9}],
            "usage": {"prompt_tokens": 4, "total_tokens": 4},
        }
    )


async def _responses_handler(_request: web.Request) -> web.Response:
    return web.json_response(
        {
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": "ok"}],
                }
            ],
            "usage": {"input_tokens": 2, "output_tokens": 1},
        }
    )


async def _audio_handler(request: web.Request) -> web.StreamResponse:
    reader = await request.multipart()
    async for part in reader:
        await part.read()
    response = web.StreamResponse(status=200, headers={"Content-Type": "text/event-stream"})
    await response.prepare(request)
    await response.write(b'data: {"choices":[{"delta":{"content":"transcript"}}]}\n\n')
    await response.write(
        b'data: {"choices":[],"usage":{"prompt_tokens":4,"completion_tokens":2}}\n\n'
    )
    await response.write(b"data: [DONE]\n\n")
    await response.write_eof()
    return response


PROTOCOL_CASES = (
    (
        "openai-chat",
        "openai-messages-dataset",
        "/v1/chat/completions",
        False,
        _chat_handler,
        lambda path: _write_jsonl(path, [_chat_record()]),
        {},
    ),
    (
        "openai-completions",
        "openai-completions-dataset",
        "/v1/completions",
        False,
        _completions_handler,
        lambda path: _write_jsonl(
            path, [{"id": "one", "prompt": "complete-me"}]
        ),
        {},
    ),
    (
        "openai-embeddings",
        "openai-embeddings-dataset",
        "/v1/embeddings",
        False,
        _embeddings_handler,
        lambda path: _write_jsonl(path, [{"id": "e1", "input": ["hello"]}]),
        {},
    ),
    (
        "openai-rerank",
        "openai-rerank-dataset",
        "/v1/rerank",
        False,
        _rerank_handler,
        lambda path: _write_jsonl(
            path, [{"id": "r1", "query": "q", "documents": ["a", "b"]}]
        ),
        {},
    ),
    (
        "openai-audio",
        "openai-audio-dataset",
        "/v1/audio/transcriptions",
        True,
        _audio_handler,
        None,
        {},
    ),
    (
        "openai-responses",
        "openai-messages-dataset",
        "/v1/responses",
        False,
        _responses_handler,
        lambda path: _write_jsonl(path, [_chat_record()]),
        {},
    ),
    (
        "openai-multimodal",
        "openai-messages-dataset",
        "/v1/chat/completions",
        False,
        _chat_handler,
        lambda path: _write_jsonl(path, [_chat_record(multimodal=True)]),
        {},
    ),
    (
        "mistral-chat",
        "openai-messages-dataset",
        "/v1/chat/completions",
        False,
        _chat_handler,
        lambda path: _write_jsonl(path, [_chat_record()]),
        {},
    ),
    (
        "kts",
        "openai-messages-dataset",
        "/v1/chat/completions",
        False,
        _chat_handler,
        lambda path: _write_jsonl(path, [_chat_record()]),
        {},
    ),
    (
        "mindie",
        "openai-messages-dataset",
        "/v1/chat/completions",
        False,
        _chat_handler,
        lambda path: _write_jsonl(path, [_chat_record()]),
        {},
    ),
)


def test_protocol_local_run_matrix_covers_every_installed_protocol() -> None:
    installed = _installed_protocol_plugins()
    covered = {plugin for plugin, *_rest in PROTOCOL_CASES}
    assert installed == REQUIRED_PROTOCOL_PLUGINS
    assert covered == installed


def test_middleware_and_observers_are_not_public_plugin_activations() -> None:
    catalog = _catalog()
    installed = {item["plugin"] for item in catalog.installed()}
    provides = {
        contract
        for item in catalog.installed()
        for contract in item["provides"]
    }
    assert installed.isdisjoint(PRIVATE_PROTOCOL_COMPONENTS)
    assert provides.isdisjoint(
        {"request-middleware", "response-observer", "protocol-diagnostics"}
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("plugin", "dataset_plugin", "endpoint", "stream", "handler", "write_dataset", "extra"),
    PROTOCOL_CASES,
    ids=[case[0] for case in PROTOCOL_CASES],
)
async def test_every_protocol_plugin_completes_definition_local_run(
    tmp_path: Path,
    plugin: str,
    dataset_plugin: str,
    endpoint: str,
    stream: bool,
    handler,
    write_dataset,
    extra: dict[str, object],
) -> None:
    dataset_path = tmp_path / f"{plugin}.jsonl"
    if plugin == "openai-audio":
        audio = tmp_path / "sample.wav"
        _wav_bytes(audio)
        _write_jsonl(
            dataset_path,
            [{"id": "audio-one", "audio_path": str(audio), "format": "wav"}],
        )
    else:
        assert write_dataset is not None
        write_dataset(dataset_path)

    async with _stub_server({endpoint: handler}) as base_url:
        definition = _definition(
            tmp_path,
            protocol=plugin,
            dataset_plugin=dataset_plugin,
            dataset_path=dataset_path,
            base_url=base_url,
            stream=stream,
            protocol_config=extra,
        )
        result = await run_benchmark(
            compile_mapping(definition),
            run_id=f"{plugin}-run",
        )

    assert result.summary.offered == result.summary.succeeded == 1
    with sqlite3.connect(result.result_db) as connection:
        run = connection.execute(
            "SELECT status,provenance_json FROM runs WHERE run_id=?",
            (f"{plugin}-run",),
        ).fetchone()
    provenance = json.loads(run[1])
    assert run[0] == "completed"
    protocol_binding = next(
        item for item in provenance["plugin_bindings"] if item["name"] == "api-under-test"
    )
    assert protocol_binding["plugin"] == plugin
