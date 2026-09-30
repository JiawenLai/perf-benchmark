import json
import os
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer
import pyarrow.parquet as pq
import pytest
import yaml

from perf_benchmark.corpus.trace_prepare import prepare_trace
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader


async def test_official_bailian_prepared_parquet_to_sqlite(tmp_path):
    value = os.environ.get("PERF_BENCHMARK_OFFICIAL_TRACE_SAMPLES")
    if not value:
        pytest.skip("set PERF_BENCHMARK_OFFICIAL_TRACE_SAMPLES to the external official sample directory")
    root = Path(value)
    source = tmp_path / "official.jsonl"
    source.write_text("\n".join((root / "qwen_a.sample.txt").read_text().splitlines()[:2]) + "\n")
    output = tmp_path / "prepared"
    prepare_trace({"source": "qwen-bailian", "source_revision": "5f7439c51ec248a0c585f7d90a41a6f57773b912",
                   "input": str(source), "model": {
        "path": str(root / "qwen-tokenizer"), "context_tokens": 32768}, "workers": 2, "queue_capacity": 4}, tmp_path, output)
    rows = pq.read_table(output / "data.parquet").to_pylist()
    binding = yaml.safe_load((output / "input.yaml").read_text())
    assert binding["loader"]["settings"]["data_files"] == str(output / "data.parquet")
    first, second = [json.loads(row["request_json"])["prompt"] for row in rows]
    received = []

    async def complete(request):
        body = await request.json()
        received.append(body)
        response = {"choices": [{"index": 0, "text": "ok", "finish_reason": "length"}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": body["max_tokens"]}}
        return web.Response(text="data: " + json.dumps(response) + "\n\ndata: [DONE]\n\n", content_type="text/event-stream")

    app = web.Application()
    app.router.add_post("/v1/completions", complete)
    async with TestServer(app) as server:
        config = {"name": "official-bailian", "pipeline": {
            "loader": {"plugin": "hf-datasets", "settings": {"dataset": "parquet", "split": "train", "data_files": str(output / "data.parquet")}},
            "normalization": {"plugin": "qwen-bailian", "settings": {}},
            "selector": {"plugin": "trace-timeline", "settings": {}},
            "executor": {"plugin": "openai-completions", "settings": {"base_url": str(server.make_url("")).rstrip("/"), "model": "mock"}},
            "scheduler": {"plugin": "trace-timeline", "settings": {"max_concurrency": 2, "max_pending_requests": 8}},
            "metrics": {"plugin": "standard", "settings": {}},
            "saver": {"plugin": "sqlite", "settings": {"path": str(tmp_path / "result.sqlite")}},
            "exporter": {},
        }}
        run = await Coordinator().execute(config, base_dir=tmp_path)
    assert run.status == "succeeded"
    assert [body["prompt"] for body in received] == [first, second]
    reader = SQLiteResultReader(Path(run.artifacts["database"]))
    assert reader.summary(run.id)["session_count"] == 2
    assert all("prompt" not in turn for turn in tuple(reader.iter_turn_records(run.id)))


async def test_official_hashed_conversation_causal_to_sqlite(tmp_path):
    value = os.environ.get("PERF_BENCHMARK_OFFICIAL_TRACE_SAMPLES")
    if not value:
        pytest.skip("official ServeGen sample is external")
    root = Path(value)
    conversation = json.loads((root / "servegen_conversations.sample.txt").read_text())[0]
    source = tmp_path / "conversation.json"
    source.write_text(json.dumps([conversation]))
    output = tmp_path / "prepared"
    prepare_trace({"source": "servegen", "mode": "hashed-conversations", "input": str(source),
                   "model": {"path": str(root / "qwen-tokenizer"), "context_tokens": 32768}}, tmp_path, output)
    received = []

    async def complete(request):
        body = await request.json()
        received.append(body["prompt"])
        response = {"choices": [{"index": 0, "text": "ok", "finish_reason": "length"}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": body["max_tokens"]}}
        return web.Response(text="data: " + json.dumps(response) + "\n\ndata: [DONE]\n\n", content_type="text/event-stream")

    app = web.Application()
    app.router.add_post("/v1/completions", complete)
    async with TestServer(app) as server:
        config = {"name": "official-servegen-conversation", "pipeline": {
            "loader": {"plugin": "hf-datasets", "settings": {"dataset": "parquet", "split": "train", "data_files": str(output / "data.parquet")}},
            "normalization": {"plugin": "servegen", "settings": {}},
            "selector": {"plugin": "trace-causal", "settings": {}},
            "executor": {"plugin": "openai-completions", "settings": {"base_url": str(server.make_url("")).rstrip("/"), "model": "mock"}},
            "scheduler": {"plugin": "trace-causal", "settings": {"max_active_sessions": 1, "max_concurrency": 1, "time_scale": 1000}},
            "metrics": {"plugin": "standard", "settings": {}},
            "saver": {"plugin": "sqlite", "settings": {"path": str(tmp_path / "conversation.sqlite")}},
            "exporter": {},
        }}
        run = await Coordinator().execute(config, base_dir=tmp_path)
    assert run.status == "succeeded" and len(received) == len(conversation)
    reader = SQLiteResultReader(Path(run.artifacts["database"]))
    assert reader.summary(run.id)["session_count"] == 1
    assert len(tuple(reader.iter_turn_records(run.id))) == len(conversation)
