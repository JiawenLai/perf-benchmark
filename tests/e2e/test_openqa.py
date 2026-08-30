from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.app.config import load_config
from perf_benchmark.pipeline.coordinator import Coordinator

PROJECT_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_CONFIG = PROJECT_ROOT / "examples" / "openqa-ollama.yaml"


def database_counts(path: str, run_id: str) -> dict[str, int]:
    with sqlite3.connect(path) as connection:
        return {
            "runs": int(connection.execute(
                "SELECT COUNT(*) FROM runs WHERE run_id = ?", (run_id,),
            ).fetchone()[0]),
            "trials": int(connection.execute(
                "SELECT COUNT(*) FROM trials WHERE run_id = ?", (run_id,),
            ).fetchone()[0]),
            "sessions": int(connection.execute(
                "SELECT COUNT(*) FROM sessions JOIN trials USING (trial_id) "
                "WHERE trials.run_id = ?", (run_id,),
            ).fetchone()[0]),
            "turns": int(connection.execute(
                "SELECT COUNT(*) FROM turns JOIN sessions USING (session_id) "
                "JOIN trials USING (trial_id) WHERE trials.run_id = ?", (run_id,),
            ).fetchone()[0]),
            "metric_points": int(connection.execute(
                "SELECT COUNT(*) FROM metric_points WHERE run_id = ?", (run_id,),
            ).fetchone()[0]),
        }


def assert_complete_run(run) -> None:
    counts = database_counts(run.artifacts["database"], run.id)
    assert run.status == "succeeded"
    assert len(run.trials) == 1
    assert len(run.sessions) == 10
    assert len(run.turns) == 10
    assert counts == {
        "runs": 1,
        "trials": 1,
        "sessions": 10,
        "turns": 10,
        "metric_points": counts["metric_points"],
    }
    assert counts["metric_points"] > 0


async def test_openqa_example_with_mock_openai(
    tmp_path: Path,
    tokenizer_path: Path,
) -> None:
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
            "id": f"sample-{index}",
            "question": " ".join(["question"] * 21),
            "chatgpt_answers": ["short answer"],
            "human_answers": [],
        }) + "\n"
        for index in range(10)
    ))
    config, base_dir = load_config(EXAMPLE_CONFIG)
    config["logging"] = {"level": "WARNING", "stream": "stderr"}
    config["hooks"] = {"modules": [], "manifests": [], "events": {}}
    config["pipeline"]["loader"]["settings"]["source"] = str(source)
    config["pipeline"]["selector"]["settings"]["tokenizer_path"] = str(tokenizer_path)
    config["pipeline"]["executor"]["settings"]["base_url"] = str(server.make_url("")).rstrip("/")
    config["pipeline"]["executor"]["settings"]["model"] = "mock"
    config["pipeline"]["saver"]["settings"]["path"] = str(tmp_path / "openqa.db")
    try:
        run = await Coordinator().execute(config, base_dir=base_dir)
    finally:
        await server.close()

    assert_complete_run(run)
    assert len(requests) == 10
    assert all(request["stream_options"] == {"include_usage": True} for request in requests)
    assert {event["name"] for event in run.events} >= {
        "run.started",
        "loader.completed",
        "request.first_output",
        "metrics.calculated",
        "saver.transaction.committed",
        "run.completed",
    }


@pytest.mark.real_e2e
@pytest.mark.skipif(
    os.getenv("PERF_BENCHMARK_REAL_E2E") != "1",
    reason="set PERF_BENCHMARK_REAL_E2E=1 to use local Ollama",
)
async def test_openqa_example_with_real_ollama() -> None:
    config, base_dir = load_config(EXAMPLE_CONFIG)
    run = await Coordinator().execute(config, base_dir=base_dir)
    assert_complete_run(run)
