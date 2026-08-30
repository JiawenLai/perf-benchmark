from __future__ import annotations

import json
import os
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.app.config import load_config
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.builtin.saver.sqlite import SQLiteResultReader

PROJECT_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_CONFIG = PROJECT_ROOT / "examples" / "openqa-ollama.yaml"


async def test_openqa_example_with_mock_openai(tmp_path, tokenizer_path) -> None:
    requests = []

    async def complete(request):
        requests.append(await request.json())
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n')
        await response.write(
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
            b'"usage":{"prompt_tokens":21,"completion_tokens":2,"total_tokens":23}}\n\n'
        )
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    source = tmp_path / "openqa.jsonl"
    source.write_text("".join(
        json.dumps({
            "id": f"sample-{index}", "question": " ".join(["question"] * 21),
            "chatgpt_answers": ["short answer"], "human_answers": [],
        }) + "\n" for index in range(10)
    ))
    config, base_dir = load_config(EXAMPLE_CONFIG)
    config["logging"] = {"level": "WARNING", "stream": "stderr"}
    config["pipeline"]["loader"]["settings"]["source"] = str(source)
    config["pipeline"]["normalization"]["settings"]["tokenizer_path"] = str(tokenizer_path)
    config["pipeline"]["executor"]["settings"]["base_url"] = str(server.make_url("")).rstrip("/")
    config["pipeline"]["executor"]["settings"]["model"] = "mock"
    config["pipeline"]["saver"]["settings"]["path"] = str(tmp_path / "openqa.db")
    try:
        run = await Coordinator().execute(config, base_dir=base_dir)
    finally:
        await server.close()

    reader = SQLiteResultReader(Path(run.artifacts["database"]))
    assert run.status == "succeeded"
    assert reader.count("run", run.id) == 1
    assert reader.count("trial", run.id) == 1
    assert reader.count("session", run.id) == 10
    assert reader.count("turn", run.id) == 10
    assert reader.count("metric", run.id) > 0
    assert len(requests) == 10
    assert run.event_counts["run.completed"] == 1
    assert run.event_counts["request.first_output"] == 10
    assert not hasattr(run, "events")


@pytest.mark.real_e2e
@pytest.mark.skipif(
    os.getenv("PERF_BENCHMARK_REAL_E2E") != "1",
    reason="set PERF_BENCHMARK_REAL_E2E=1 to use local Ollama",
)
async def test_openqa_example_with_real_ollama() -> None:
    config, base_dir = load_config(EXAMPLE_CONFIG)
    run = await Coordinator().execute(config, base_dir=base_dir)
    reader = SQLiteResultReader(Path(run.artifacts["database"]))
    assert run.status == "succeeded"
    assert reader.count("turn", run.id) == 10
