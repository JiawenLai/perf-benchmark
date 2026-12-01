"""Cross-tool export must match independently calculated formal request facts."""

import asyncio
import json
from pathlib import Path
from statistics import fmean
import sys

from aiohttp import web
import pytest

from benchmarks.cross_tool_runners.ours import extract_results, main, prepare_ours
from benchmarks.cross_tool_runners.verify_ours import verify
from perf_benchmark.app.config import load_config
from perf_benchmark.app.main import execute_config


def test_ours_runner_prepares_real_service_workload(tmp_path, tokenizer_path):
    output = tmp_path / "ollama"
    command = prepare_ours(
        output, "http://127.0.0.1:11434/v1", tokenizer_path,
        request_count=2, completion_tokens=32, model="qwen3.5:0.8b", prompt="Hello",
    )
    config = json.loads(Path(command[-1]).read_text())
    executor = config["pipeline"]["executor"]["settings"]
    assert executor["base_url"] == "http://127.0.0.1:11434"
    assert executor["model"] == "qwen3.5:0.8b"
    assert executor["max_tokens"] == 32
    assert config["hooks"]["events"]["trial.before_start"][0]["settings"]["parameters"] == {"temperature": 0}
    rows = [json.loads(line) for line in (output / "fixture.jsonl").read_text().splitlines()]
    assert len(rows) == 2
    assert all(row["messages"] == [{"role": "user", "content": "Hello"}] for row in rows)
    assert config["pipeline"]["normalization"]["settings"]["tokenizer_path"] == str(tokenizer_path.resolve())


def test_ours_runner_preserves_explicit_reasoning_effort(tmp_path, tokenizer_path):
    command = prepare_ours(
        tmp_path / "parameters", "http://127.0.0.1:11434/v1", tokenizer_path,
        request_count=1, reasoning_effort="none",
    )
    config = json.loads(Path(command[-1]).read_text())
    assert config["hooks"]["events"]["trial.before_start"][0]["settings"]["parameters"] == {
        "temperature": 0, "reasoning_effort": "none",
    }


@pytest.mark.parametrize("reference", [False, True])
@pytest.mark.parametrize("monitor", [False, True])
def test_ours_cli_configures_reference_and_monitor_independently(
    tmp_path, tokenizer_path, monkeypatch, reference, monitor,
):
    output = tmp_path / "run"
    metrics_url = "https://metrics.example:9443/worker/metrics"
    argv = [
        "ours", "--base-url", "http://inference.example:8000/v1", "--tokenizer",
        str(tokenizer_path), "--output-dir", str(output), "--requests", "1", "--prepare-only",
        "--reasoning-effort", "none", "--disable-thinking",
    ]
    if reference:
        argv.append("--aisbench-reference")
    if monitor:
        argv.extend(["--prefix-cache-metrics-url", metrics_url])
    monkeypatch.setattr(sys, "argv", argv)
    main()
    config = json.loads((output / "Run.yaml").read_text())
    executor = config["pipeline"]["executor"]["settings"]
    assert executor["base_url"] == "http://inference.example:8000"
    assert config["pipeline"]["metrics"]["settings"] == ({"aisbench": True} if reference else {})
    assert executor.get("aisbench_tokenizer_path") == (str(tokenizer_path.resolve()) if reference else None)
    if monitor:
        assert config["application"]["prefix_cache"]["targets"] == [{"name": "backend", "url": metrics_url}]
    else:
        assert "prefix_cache" not in config.get("application", {})
    assert config["hooks"]["events"]["trial.before_start"] == [{
        "hook": "request-parameters", "settings": {"parameters": {
            "temperature": 0, "reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False},
        }},
    }]


@pytest.mark.parametrize("invalid_url", ["", "/metrics", "https://token@example/metrics", "http://example/?token=x"])
def test_invalid_monitor_url_preserves_runner_artifacts(tmp_path, tokenizer_path, invalid_url):
    fixture = tmp_path / "fixture.jsonl"
    fixture.write_text("previous fixture")
    with pytest.raises(ValueError, match="target URL"):
        prepare_ours(tmp_path, "http://inference.example", tokenizer_path, prefix_cache_metrics_url=invalid_url)
    assert fixture.read_text() == "previous fixture"
    assert not (tmp_path / "Run.yaml").exists()


def test_ours_runner_preserves_distinct_prompts_and_generation_bound(tmp_path, tokenizer_path):
    prompts = ["first request", "second request"]
    output = tmp_path / "distinct"
    command = prepare_ours(
        output, "http://127.0.0.1:11434/v1", tokenizer_path,
        request_count=2, prompts=prompts, completion_tokens=256,
        model="qwen3.5:0.8b", reasoning_effort="none",
    )
    rows = [json.loads(line) for line in (output / "fixture.jsonl").read_text().splitlines()]
    assert [row["messages"][0]["content"] for row in rows] == prompts
    config = json.loads(Path(command[-1]).read_text())
    executor = config["pipeline"]["executor"]["settings"]
    assert executor["max_tokens"] == 256
    assert config["hooks"]["events"]["trial.before_start"][0]["settings"]["parameters"] == {"temperature": 0, "reasoning_effort": "none"}
    with pytest.raises(ValueError, match="exactly requests"):
        prepare_ours(tmp_path / "mismatch", "http://127.0.0.1:11434/v1", tokenizer_path,
                     request_count=3, prompts=prompts)


@pytest.mark.parametrize("stream", [True, False])
async def test_actual_result_reader_export_matches_ns_facts(tmp_path, tokenizer_path, stream):
    shared = [{"messages": [{"role": "user", "content": "A " * 32}]} for _ in range(3)]
    (tokenizer_path.parent / "requests.json").write_text(json.dumps(shared))
    requests = 0

    async def handle(request):
        nonlocal requests
        requests += 1
        body = await request.json()
        assert body["stream"] is stream
        assert body["max_tokens"] == 8
        if requests == 2:
            return web.json_response({"error": {"message": "planned failure"}}, status=500)
        usage = {"prompt_tokens": 32, "completion_tokens": 8, "total_tokens": 40}
        if not stream:
            return web.json_response({
                "choices": [{"index": 0, "message": {"role": "assistant", "content": " A" * 8},
                             "finish_reason": "stop"}],
                "usage": usage,
            })
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"index":0,"delta":{"role":"assistant"}}]}\n\n')
        await asyncio.sleep(0.003)
        await response.write(b'data: {"choices":[{"index":0,"delta":{"content":" A"}}]}\n\n')
        await asyncio.sleep(0.003)
        await response.write(("data: " + json.dumps({
            "choices": [{"index": 0, "delta": {"content": " A" * 7}, "finish_reason": "stop"}],
            "usage": usage,
        }) + "\n\n").encode())
        await response.write(b"data: [DONE]\n\n")
        await response.write_eof()
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", handle)
    server = web.AppRunner(app)
    await server.setup()
    site = web.TCPSite(server, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    output = tmp_path / "case"
    try:
        command = prepare_ours(output, f"http://127.0.0.1:{port}", tokenizer_path,
                               request_count=3, concurrency=1, stream=stream)
        config, base_dir = load_config(Path(command[-1]))
        await execute_config(config, base_dir)
    finally:
        await server.cleanup()

    normalized = extract_results(output, request_count=3)
    raw = json.loads((output / "raw-resultreader.json").read_text())
    per_request = json.loads((output / "per-request.json").read_text())
    assert requests == 3
    for name, expected in {
        "requested": 3, "submitted": 3, "succeeded": 2, "failed": 1,
        "input_tokens": 64, "output_tokens": 16, "attempts": 3,
    }.items():
        assert normalized["counts"][name] == expected
    succeeded = [row for row in per_request if row["status"] == "succeeded"]
    assert len(succeeded) == 2
    e2es = []
    ttfts = []
    tpots = []
    for row in succeeded:
        facts = row["request"]
        e2e_ms = (facts["response_completed_ns"] - facts["started_ns"]) / 1e6
        e2es.append(e2e_ms)
        assert row["metrics"]["e2e_ms"]["value"] == pytest.approx(e2e_ms, abs=1e-9)
        assert row["metrics"]["e2e_ms"]["native_unit"] == "s"
        if stream:
            assert facts["output_event_count"] == 2  # The role-only JSON is not content.
            ttft_ms = (facts["first_output_ns"] - facts["started_ns"]) / 1e6
            tpot_ms = (facts["last_output_ns"] - facts["first_output_ns"]) / 1e6 / 7
            ttfts.append(ttft_ms)
            tpots.append(tpot_ms)
            assert row["metrics"]["ttft_ms"]["value"] == pytest.approx(ttft_ms, abs=1e-9)
            assert row["metrics"]["tpot_ms"]["value"] == pytest.approx(tpot_ms, abs=1e-9)
            last_ms = (facts["last_output_ns"] - facts["started_ns"]) / 1e6
            drain_ms = (facts["response_completed_ns"] - facts["last_output_ns"]) / 1e6
            assert row["metrics"]["time_to_last_output_ms"]["value"] == pytest.approx(last_ms, abs=1e-9)
            assert row["metrics"]["response_drain_ms"]["value"] == pytest.approx(drain_ms, abs=1e-9)
            assert last_ms + drain_ms == pytest.approx(e2e_ms, abs=1e-9)
        else:
            for name in ("ttft_ms", "tpot_ms", "response_drain_ms"):
                assert row["metrics"][name]["value"] is None
                assert row["metrics"][name]["unavailable_reason"] == "non_streaming_response"
    assert normalized["metrics"]["e2e_ms"]["stats"]["n"] == 2
    assert normalized["metrics"]["e2e_ms"]["value"] == pytest.approx(fmean(e2es), abs=1e-9)
    assert normalized["raw_distributions"]["e2e_ms"] == pytest.approx(e2es, abs=1e-9)
    if stream:
        assert normalized["metrics"]["ttft_ms"]["value"] == pytest.approx(fmean(ttfts), abs=1e-9)
        assert normalized["metrics"]["tpot_ms"]["value"] == pytest.approx(fmean(tpots), abs=1e-9)
        assert normalized["metrics"]["itl_ms"]["stats"]["n"] == 2
    else:
        for name in ("ttft_ms", "tpot_ms", "itl_ms"):
            assert normalized["metrics"][name]["value"] is None
            assert normalized["metrics"][name]["unavailable_reason"] == "non_streaming_response"
    overall = next(window for window in raw["windows"] if window["window"] == "overall")
    duration = (overall["end_ns"] - overall["start_ns"]) / 1e9
    assert normalized["metrics"]["benchmark_duration"]["value"] == pytest.approx(duration, rel=0, abs=1e-15)
    assert normalized["metrics"]["request_throughput"]["value"] == pytest.approx(2 / duration)
    assert normalized["metrics"]["input_token_throughput"]["value"] == pytest.approx(64 / duration)
    assert normalized["metrics"]["output_token_throughput"]["value"] == pytest.approx(16 / duration)
    assert verify(output)["passed"]
    preserved_normalized = (output / "normalized.json").read_bytes()
    raw["overall_metrics"]["window_duration"]["statistics"]["value"] /= 1000
    (output / "raw-resultreader.json").write_text(json.dumps(raw))
    invalid = verify(output)
    assert [item["name"] for item in invalid["checks"] if not item["passed"]] == ["window_duration"]
    assert (output / "normalized.json").read_bytes() == preserved_normalized
