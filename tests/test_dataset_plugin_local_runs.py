"""Ticket 02 — every installed Dataset Plugin completes a local Run."""

from __future__ import annotations

import json
import sqlite3
import wave
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pytest
from aiohttp import web

from perf_benchmark.application.run.benchmark import run_benchmark
from perf_benchmark.config.benchmark_definition import compile_mapping
from perf_benchmark.plugins import register
from perf_benchmark.plugins.host.catalog import IndependentPluginCatalog


class _ReversibleTokenizer:
    vocab_size = 256
    all_special_ids = [0, 1]

    def decode(self, token_ids) -> str:
        return " ".join(f"t{value}" for value in token_ids)

    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        if text.startswith("t"):
            return [int(value[1:]) for value in text.split()]
        return [ord(character) for character in text]


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> Path:
    path.write_text(
        "".join(json.dumps(row) + "\n" for row in rows),
        encoding="utf-8",
    )
    return path


def _tiny_wav(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(8000)
        stream.writeframes(b"\0\0" * 8)
    return path


def _fixed_concurrency() -> dict[str, object]:
    return {
        "concurrency": 1,
        "measured_candidates_count": 1,
        "warmup": {"kind": "disabled"},
    }


def _fixed_active_sessions() -> dict[str, object]:
    return {
        "active_sessions": 1,
        "max_in_flight_requests": 1,
        "think_time": {"kind": "zero"},
        "context": {"kind": "recorded"},
        "skip_first_turn": False,
        "max_request_turns": 2,
        "error_policy": "end-session",
        "on_exhaustion": "stop",
        "ready_selection": "round-robin",
        "session_reselection_probability": 0,
        "measured_candidates_count": 1,
        "repetitions": 1,
        "allocation": {
            "points": "reuse",
            "repetitions": "disjoint",
            "on_exhaustion": "cycle",
        },
        "warmup": {"kind": "disabled"},
    }


@dataclass(frozen=True)
class DatasetCase:
    plugin: str
    workload: str
    protocol: str
    prepare: Callable[[Path], dict[str, object]]
    protocol_config: dict[str, object] | None = None


def _recipe_row(plugin: str) -> dict[str, object]:
    rows = {
        "alpaca-dataset": {
            "id": "a1",
            "conversations": [
                {"from": "human", "value": "hello"},
                {"from": "gpt", "value": "world"},
            ],
        },
        "gsm8k-dataset": {"id": "g1", "question": "2+2?", "answer": "4"},
        "humaneval-dataset": {
            "id": "h1",
            "prompt": "def add(a, b):\n",
            "canonical_solution": "    return a + b\n",
        },
        "longalpaca-dataset": {
            "id": "l1",
            "instruction": "Summarize",
            "input": "long text",
            "output": "summary",
        },
        "longbench_v1-dataset": {"id": "lb1", "question": "What happened?"},
        "mbpp-dataset": {"id": "m1", "prompt": "Write add", "code": "def add(a,b): return a+b"},
        "math500-dataset": {"id": "math1", "problem": "1+1", "solution": "2"},
        "openqa-dataset": {
            "id": "o1",
            "question": "Capital of France?",
            "chatgpt_answers": ["Paris"],
        },
        "sharegpt-single-dataset": {
            "id": "s1",
            "conversations": [
                {"from": "human", "value": "hi"},
                {"from": "gpt", "value": "hello"},
            ],
        },
    }
    return rows[plugin]


def _prepare_path_dataset(plugin: str, rows: list[dict[str, object]]):
    def prepare(tmp_path: Path) -> dict[str, object]:
        path = _write_jsonl(tmp_path / f"{plugin}.jsonl", rows)
        return {"path": str(path)}

    return prepare


def _prepare_field_map(tmp_path: Path) -> dict[str, object]:
    path = _write_jsonl(
        tmp_path / "field-map.jsonl",
        [{"id": "q1", "prompt": "What is 2+2?", "answer": "4"}],
    )
    return {
        "path": str(path),
        "settings": {"prompt": "prompt", "answer": "answer", "id": "id"},
    }


def _prepare_production_trace(tmp_path: Path) -> dict[str, object]:
    path = _write_jsonl(
        tmp_path / "production-trace.jsonl",
        [
            {
                "request_id": "production-id",
                "timestamp": "2026-01-02T03:04:05Z",
                "headers": {},
                "request_body": {
                    "model": "trace-model",
                    "messages": [{"role": "user", "content": "private prompt"}],
                    "max_tokens": 17,
                },
            }
        ],
    )
    return {
        "path": str(path),
        "settings": {"hmac_key": "secret"},
    }


def _prepare_audio(tmp_path: Path) -> dict[str, object]:
    audio = _tiny_wav(tmp_path / "media" / "sample.wav")
    path = _write_jsonl(
        tmp_path / "openai-audio.jsonl",
        [{"id": "a1", "audio_path": str(audio), "format": "wav"}],
    )
    return {"path": str(path)}


def _prepare_generated(tmp_path: Path) -> dict[str, object]:
    tokenizer = tmp_path / "tokenizer"
    tokenizer.mkdir()
    return {
        "generation": {
            "kind": "tokenizer-random",
            "input_kind": "chat",
            "count": 1,
            "input_tokens": {"distribution": "constant", "value": 4},
            "requested_output_tokens": {"distribution": "constant", "value": 2},
        },
        "tokenizer": {"path": str(tokenizer)},
    }


_SHAREGPT_ROW = {
    "id": "conversation-1",
    "conversations": [
        {"from": "human", "value": "first question"},
        {"from": "gpt", "value": "first answer"},
        {"from": "human", "value": "second question"},
        {"from": "gpt", "value": "second answer"},
    ],
}

_MT_BENCH_ROW = {"id": "mt-1", "turns": ["first question", "second question"]}

_LOOGLE_ROW = {
    "id": "loogle-1",
    "input": "A short document about cats.",
    "qa_pairs": [{"Q": "What animal?", "A": "cats"}],
}

_OPENAI_CONVERSATION_ROW = {
    "id": "conv-1",
    "messages": [
        {"role": "user", "content": "first question"},
        {"role": "assistant", "content": "first answer"},
        {"role": "user", "content": "second question"},
        {"role": "assistant", "content": "second answer"},
    ],
}

_OPENAI_MESSAGES_ROW = {
    "id": "request-1",
    "messages": [{"role": "user", "content": "hello"}],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1},
    "token_name": "user-1",
    "created": "2026-08-20T00:00:00Z",
}

_SWE_ROW = {
    "id": "swe-1",
    "messages": [{"role": "user", "content": "fix the bug"}],
    "usage": {"prompt_tokens": 2, "completion_tokens": 1},
    "token_name": "session-1",
    "created": "2026-08-20T00:00:00Z",
    "response_body_content": "done",
}


DATASET_CASES: tuple[DatasetCase, ...] = (
    *(
        DatasetCase(
            plugin,
            "fixed-concurrency",
            "openai-chat",
            _prepare_path_dataset(plugin, [_recipe_row(plugin)]),
        )
        for plugin in (
            "alpaca-dataset",
            "gsm8k-dataset",
            "humaneval-dataset",
            "longalpaca-dataset",
            "longbench_v1-dataset",
            "mbpp-dataset",
            "math500-dataset",
            "openqa-dataset",
            "sharegpt-single-dataset",
        )
    ),
    DatasetCase(
        "sharegpt-dataset",
        "fixed-concurrency",
        "openai-chat",
        _prepare_path_dataset("sharegpt-dataset", [_SHAREGPT_ROW]),
    ),
    DatasetCase(
        "loogle-dataset",
        "fixed-concurrency",
        "openai-chat",
        _prepare_path_dataset("loogle-dataset", [_LOOGLE_ROW]),
    ),
    DatasetCase(
        "mt-bench-dataset",
        "fixed-active-sessions",
        "openai-chat",
        _prepare_path_dataset("mt-bench-dataset", [_MT_BENCH_ROW]),
    ),
    DatasetCase(
        "openai-conversation-dataset",
        "fixed-active-sessions",
        "openai-chat",
        _prepare_path_dataset("openai-conversation-dataset", [_OPENAI_CONVERSATION_ROW]),
    ),
    DatasetCase(
        "openai-messages-dataset",
        "fixed-concurrency",
        "openai-chat",
        _prepare_path_dataset("openai-messages-dataset", [_OPENAI_MESSAGES_ROW]),
    ),
    DatasetCase(
        "swe-dataset",
        "fixed-concurrency",
        "openai-chat",
        _prepare_path_dataset("swe-dataset", [_SWE_ROW]),
    ),
    DatasetCase(
        "openai-completions-dataset",
        "fixed-concurrency",
        "openai-completions",
        _prepare_path_dataset(
            "openai-completions-dataset",
            [{"id": "c1", "prompt": "complete", "usage": {"prompt_tokens": 2}}],
        ),
        {"endpoint": "/v1/completions", "stream": False},
    ),
    DatasetCase(
        "openai-embeddings-dataset",
        "fixed-concurrency",
        "openai-embeddings",
        _prepare_path_dataset(
            "openai-embeddings-dataset",
            [{"id": "e1", "input": ["one", "two"]}],
        ),
        {"endpoint": "/v1/embeddings", "stream": False},
    ),
    DatasetCase(
        "openai-rerank-dataset",
        "fixed-concurrency",
        "openai-rerank",
        _prepare_path_dataset(
            "openai-rerank-dataset",
            [{"id": "r1", "query": "q", "documents": ["a", "b"]}],
        ),
        {"endpoint": "/v1/rerank", "stream": False},
    ),
    DatasetCase(
        "openai-audio-dataset",
        "fixed-concurrency",
        "openai-audio",
        _prepare_audio,
        {"endpoint": "/v1/audio/transcriptions", "stream": True},
    ),
    DatasetCase(
        "field-map-dataset",
        "fixed-concurrency",
        "openai-chat",
        _prepare_field_map,
    ),
    DatasetCase(
        "production-trace-dataset",
        "fixed-concurrency",
        "openai-chat",
        _prepare_production_trace,
    ),
    DatasetCase(
        "generated-dataset",
        "fixed-concurrency",
        "openai-chat",
        _prepare_generated,
    ),
)


def test_matrix_covers_every_installed_dataset_plugin() -> None:
    installed = {
        item["plugin"]
        for item in _catalog().installed()
        if "dataset" in item["provides"]
    }
    covered = {case.plugin for case in DATASET_CASES}
    missing = sorted(installed - covered)
    assert not missing, f"installed Dataset Plugins missing from test matrix: {missing}"
    assert covered == installed


def _definition(
    tmp_path: Path,
    case: DatasetCase,
    *,
    base_url: str,
    dataset_config: dict[str, object],
) -> dict[str, object]:
    workload_config = (
        _fixed_active_sessions() if case.workload == "fixed-active-sessions" else _fixed_concurrency()
    )
    protocol_config = {
        "base_url": base_url,
        "model": "local-model",
        "stream": False,
        **(case.protocol_config or {}),
    }
    return {
        "benchmark": {
            "seed": 47,
            "fact_store": {"database": str(tmp_path / f"{case.plugin}.sqlite")},
        },
        "activations": [
            {
                "name": "corpus-under-test",
                "plugin": case.plugin,
                "config": dataset_config,
            },
            {"name": "selection-under-test", "plugin": "selection"},
            {
                "name": "load-under-test",
                "plugin": case.workload,
                "config": workload_config,
            },
            {
                "name": "api-under-test",
                "plugin": case.protocol,
                "config": protocol_config,
            },
        ],
    }


@asynccontextmanager
async def _stub_server(protocol: str):
    calls = 0

    async def chat(_request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
        return web.json_response(
            {
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    async def completions(_request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
        return web.json_response(
            {
                "choices": [{"text": "ok"}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1},
            }
        )

    async def embeddings(_request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
        return web.json_response(
            {
                "data": [{"embedding": [0.1, 0.2]}],
                "usage": {"prompt_tokens": 4, "total_tokens": 4},
            }
        )

    async def rerank(_request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
        return web.json_response(
            {
                "results": [{"index": 0, "relevance_score": 0.9}],
                "usage": {"prompt_tokens": 7, "total_tokens": 7},
            }
        )

    async def audio(request: web.Request) -> web.StreamResponse:
        nonlocal calls
        calls += 1
        reader = await request.multipart()
        async for part in reader:
            await part.read()
        response = web.StreamResponse(
            status=200, headers={"Content-Type": "text/event-stream"}
        )
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"transcript"}}]}\n\n')
        await response.write(
            b'data: {"choices":[],"usage":{"prompt_tokens":4,"completion_tokens":2}}\n\n'
        )
        await response.write(b"data: [DONE]\n\n")
        await response.write_eof()
        return response

    routes = {
        "openai-chat": ("/v1/chat/completions", chat),
        "openai-completions": ("/v1/completions", completions),
        "openai-embeddings": ("/v1/embeddings", embeddings),
        "openai-rerank": ("/v1/rerank", rerank),
        "openai-audio": ("/v1/audio/transcriptions", audio),
    }
    path, handler = routes[protocol]
    app = web.Application()
    app.router.add_post(path, handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}", lambda: calls
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", DATASET_CASES, ids=[case.plugin for case in DATASET_CASES])
async def test_dataset_plugin_completes_local_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: DatasetCase
) -> None:
    if case.plugin == "generated-dataset":
        monkeypatch.setattr(
            "perf_benchmark.application.preparation.dataset_preparation._load_tokenizer",
            lambda _config: _ReversibleTokenizer(),
        )
    dataset_config = case.prepare(tmp_path)
    async with _stub_server(case.protocol) as (base_url, calls):
        compiled = compile_mapping(
            _definition(tmp_path, case, base_url=base_url, dataset_config=dataset_config)
        )
        result = await run_benchmark(compiled, run_id=f"{case.plugin}-run")

    assert calls() >= 1
    assert result.summary.offered >= 1
    assert result.summary.succeeded >= 1
    with sqlite3.connect(result.result_db) as connection:
        provenance = json.loads(
            connection.execute(
                "SELECT provenance_json FROM runs WHERE run_id=?",
                (f"{case.plugin}-run",),
            ).fetchone()[0]
        )
    assert case.plugin in {item["plugin"] for item in provenance["plugin_bindings"]}
