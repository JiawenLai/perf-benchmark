from __future__ import annotations

import json
import os
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.app.config import load_config
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("config_name", ["openqa-ollama.yaml", "openqa-non-stream.yaml"])
async def test_openqa_example_with_mock_openai(tmp_path, tokenizer_path, config_name) -> None:
    requests = []
    sensitive = "SENSITIVE_PROMPT_BODY"

    async def complete(request):
        requests.append(await request.json())
        if not requests[-1]["stream"]:
            return web.json_response({
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 21, "completion_tokens": 2, "total_tokens": 23},
            })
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
    source.write_text(
        "".join(
            json.dumps(
                {
                    "id": f"sample-{index}",
                    "question": " ".join([sensitive] * 21),
                    "chatgpt_answers": ["short answer"],
                    "human_answers": [],
                }
            )
            + "\n"
            for index in range(10)
        )
    )
    config, base_dir = load_config(PROJECT_ROOT / "examples" / config_name)
    config["logging"] = {"level": "WARNING", "stream": "stderr"}
    config["pipeline"]["loader"]["settings"]["data_files"] = [str(source)]
    config["pipeline"]["normalization"]["settings"]["tokenizer_path"] = str(tokenizer_path)
    config["pipeline"]["executor"]["settings"]["base_url"] = str(server.make_url("")).rstrip("/")
    config["pipeline"]["executor"]["settings"]["model"] = "mock"
    config["pipeline"]["scheduler"] = {
        "plugin": "single-turn-closed-loop",
        "settings": {
            "max_concurrency": [1, 2], "repetitions": 2,
            "stop": {"session_count": 10}, "on_exhausted": "error",
        },
    }
    config["pipeline"]["metrics"]["settings"] = {
        "steady": {"min_ratio": 0.9, "min_duration_s": 0.000001}
    }
    config["pipeline"]["saver"]["settings"]["path"] = str(tmp_path / "openqa.db")
    try:
        run = await Coordinator().execute(config, base_dir=base_dir)
    finally:
        await server.close()

    reader = SQLiteResultReader(Path(run.artifacts["database"]))
    assert run.status == "succeeded"
    summary = reader.summary(run.id)
    assert summary["trial_count"] == 4
    assert summary["session_count"] == 40
    assert summary["turn_count"] == 40
    assert summary["metric_count"] > 0
    assert len(requests) == 40
    trials = reader.trials(run.id)
    assert all(
        len(
            reader.metric_windows(
                run.id,
                scope="trial",
                scope_id=trial["trial_id"],
            )
        )
        == 5
        for trial in trials
    )
    overall = reader.metric_points(
        run.id,
        scope="trial",
        scope_id=trials[0]["trial_id"],
        window="overall",
    )
    assert len(overall) == 74
    assert overall["offered"]["statistics"]["value"] == 10
    assert overall["admitted"]["statistics"]["value"] == 10
    assert len(reader.comparison_points(run.id)) == 2
    repeated = reader.metric_points(
        run.id,
        scope="comparison",
        scope_id="max-concurrency-1",
        window="overall",
        names={"ttft"},
    )
    if config_name == "openqa-ollama.yaml":
        assert "p50_median" in repeated["ttft"]["statistics"]
        assert run.event_counts["request.first_output"] == 40
    else:
        assert all(
            body["stream"] is False and body["temperature"] == 0.1 and body["think"] is False
            and "stream_options" not in body
            for body in requests
        )
        assert run.event_counts["trial.before_start"] == 4
        assert all(trial["parameters"]["request_parameters"] == {
            "stream": False, "temperature": 0.1, "think": False,
        } for trial in trials)
        assert config["pipeline"]["executor"]["settings"]["stream"] is True
        assert "request.first_output" not in run.event_counts
        assert {row["measurements"]["response_mode"] for row in reader.attempt_records(run.id)} == {
            "non_stream"
        }
    assert run.event_counts["run.completed"] == 1
    assert not hasattr(run, "events")
    database_bytes = Path(run.artifacts["database"]).read_bytes()
    assert sensitive.encode() not in database_bytes
    assert str(source).encode() not in database_bytes


@pytest.mark.real_e2e
@pytest.mark.parametrize(
    "config_name,expected_turns",
    [("openqa-ollama.yaml", 30), ("openqa-non-stream.yaml", 10)],
)
@pytest.mark.skipif(
    os.getenv("PERF_BENCHMARK_REAL_E2E") != "1",
    reason="set PERF_BENCHMARK_REAL_E2E=1 to use local Ollama",
)
async def test_openqa_example_with_real_ollama(tmp_path, config_name, expected_turns) -> None:
    config, base_dir = load_config(PROJECT_ROOT / "examples" / config_name)
    config["pipeline"]["saver"]["settings"]["path"] = str(tmp_path / "openqa-real.db")
    run = await Coordinator().execute(config, base_dir=base_dir)
    reader = SQLiteResultReader(Path(run.artifacts["database"]))
    assert run.status == "succeeded"
    assert reader.summary(run.id)["turn_count"] == expected_turns
    if config_name == "openqa-non-stream.yaml":
        assert {row["measurements"]["response_mode"] for row in reader.attempt_records(run.id)} == {
            "non_stream"
        }
