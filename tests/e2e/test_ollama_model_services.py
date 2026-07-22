from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import toml

pytestmark = pytest.mark.e2e
CHAT_MODEL = os.getenv("PERF_OLLAMA_CHAT_MODEL", "qwen3.5:0.8b")
EMBEDDING_MODEL = os.getenv("PERF_OLLAMA_EMBEDDING_MODEL", "all-minilm")
AUDIO_MODEL = os.getenv("PERF_OLLAMA_AUDIO_MODEL", "gabegoodhart/granite4.1-speech:2b")
AUDIO_FIXTURE = Path(__file__).parents[1] / "fixtures/e2e/hello.wav"


def _write_jsonl(path: Path, rows: list[dict]) -> Path:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
    return path


def _run_case(
    tmp_path: Path,
    *,
    name: str,
    base_url: str,
    model: str,
    protocol: str,
    endpoint: str,
    adapter: str,
    source: Path,
    stream: bool,
    dataset_format: str = "jsonl",
    fixed_output_tokens: int | None = None,
) -> Path:
    result_db = tmp_path / f"{name}.db"
    dataset = {
        "path": str(source),
        "format": dataset_format,
        "adapter": adapter,
        "work_dir": str(tmp_path / f"{name}-work"),
        "memory_budget_mb": 64,
        "ingest_batch_rows": 8,
        "ingest_batch_bytes": 4 * 1024 * 1024,
        "prefetch_units": 2,
        "prefetch_bytes": 4 * 1024 * 1024,
    }
    if fixed_output_tokens is not None:
        dataset["fixed_output_tokens"] = fixed_output_tokens
    config = {
        "metadata": {"validation": f"ollama-{name}"},
        "target": {
            "base_url": base_url,
            "model": model,
            "protocol": protocol,
            "endpoint": endpoint,
            "stream": stream,
            "timeout_s": 180,
        },
        "dataset": dataset,
        "workload": {"kind": "fixed-concurrency", "concurrency": 1},
        "output": {"result_db": str(result_db), "console": False},
    }
    config_path = tmp_path / f"{name}.toml"
    config_path.write_text(toml.dumps(config), encoding="utf-8")
    log_path = tmp_path / f"{name}.log"
    executable = Path(sys.executable).with_name("perf-benchmark")
    command = [
        str(executable),
        "--log-file",
        str(log_path),
        "--log-max-bytes",
        "1048576",
        "--debug",
        "run",
        "--config",
        str(config_path),
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    logs = log_path.read_text(encoding="utf-8")
    for message in ("model_preflight_start", "dataset_prepare_start", "RequestCompleted"):
        assert message in logs
    return result_db


def _assert_success(result_db: Path, *, completion_tokens: int | None = None) -> None:
    with sqlite3.connect(result_db) as connection:
        assert connection.execute("select status from runs").fetchall() == [("completed",)]
        assert connection.execute("select status from trials").fetchall() == [("completed",)]
        row = connection.execute(
            "select count(*), sum(outcome = 'success'), min(http_status), "
            "total(coalesce(completion_tokens, 0)) from request_results"
        ).fetchone()
    assert row[:3] == (1, 1, 200)
    if completion_tokens is not None:
        assert row[3] == completion_tokens


def test_multimodal_service_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    source = tmp_path / "image-manifest.json"
    source.write_text(
        json.dumps(
            {
                "kind": "image",
                "count": 1,
                "seed": 2024,
                "asset_dir": str(tmp_path / "images"),
                "image": {"width": 16, "height": 16},
            }
        ),
        encoding="utf-8",
    )
    result_db = _run_case(
        tmp_path,
        name="multimodal",
        base_url=ollama_service.base_url,
        model=CHAT_MODEL,
        protocol="openai-multimodal",
        endpoint="/v1/chat/completions",
        adapter="openai-messages",
        source=source,
        stream=True,
        dataset_format="synthetic-token",
        fixed_output_tokens=8,
    )
    _assert_success(result_db)


def test_embedding_service_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(EMBEDDING_MODEL)
    source = _write_jsonl(tmp_path / "embedding.jsonl", [{"id": "e1", "input": ["hello"]}])
    result_db = _run_case(
        tmp_path,
        name="embedding",
        base_url=ollama_service.base_url,
        model=EMBEDDING_MODEL,
        protocol="openai-embeddings",
        endpoint="/v1/embeddings",
        adapter="openai-embeddings",
        source=source,
        stream=False,
    )
    _assert_success(result_db, completion_tokens=0)


@contextmanager
def _rerank_adapter(ollama_service, captured: dict):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/v1/models":
                self.send_error(404)
                return
            self._json(200, {"data": [{"id": CHAT_MODEL, "object": "model"}]})

        def do_POST(self) -> None:
            if self.path != "/v1/rerank":
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length))
            captured["request"] = payload
            prompt = f"Query: {payload['query']}\nDocuments: {payload['documents']}\nReply OK."
            request = urllib.request.Request(
                f"{ollama_service.base_url}/v1/chat/completions",
                data=json.dumps(
                    {
                        "model": CHAT_MODEL,
                        "messages": [{"role": "user", "content": prompt}],
                        "stream": False,
                        "max_tokens": 1,
                    }
                ).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=180) as response:
                captured["ollama_status"] = response.status
                usage = json.load(response).get("usage", {})
            results = [
                {"index": index, "relevance_score": float(index == 0)}
                for index in range(len(payload["documents"]))
            ]
            self._json(200, {"results": results, "usage": usage})

        def _json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *_args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_rerank_adapter_path_calls_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    source = _write_jsonl(
        tmp_path / "rerank.jsonl",
        [{"id": "r1", "query": "best database", "documents": ["SQLite", "orange"]}],
    )
    captured: dict = {}
    with _rerank_adapter(ollama_service, captured) as base_url:
        result_db = _run_case(
            tmp_path,
            name="rerank",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-rerank",
            endpoint="/v1/rerank",
            adapter="openai-rerank",
            source=source,
            stream=False,
        )
    _assert_success(result_db, completion_tokens=0)
    assert captured["ollama_status"] == 200
    assert captured["request"]["documents"] == ["SQLite", "orange"]


def test_audio_transcription_service_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    assert AUDIO_FIXTURE.is_file()
    ollama_service.pull(AUDIO_MODEL)
    source = _write_jsonl(
        tmp_path / "audio.jsonl",
        [{"id": "a1", "audio_path": str(AUDIO_FIXTURE), "format": "wav"}],
    )
    result_db = _run_case(
        tmp_path,
        name="audio",
        base_url=ollama_service.base_url,
        model=AUDIO_MODEL,
        protocol="openai-audio",
        endpoint="/v1/audio/transcriptions",
        adapter="openai-audio",
        source=source,
        stream=False,
    )
    _assert_success(result_db)
