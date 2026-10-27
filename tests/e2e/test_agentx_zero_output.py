"""AgentX source output counts remain distinct from the replay request budget."""

import json
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer
import pyarrow.parquet as pq
import pytest

from perf_benchmark.corpus.trace_prepare import prepare_trace
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader


def source_file(tmp_path):
    source = tmp_path / "agentx.jsonl"
    source.write_text(json.dumps({
        "id": "zero-output", "models": ["source-model"], "block_size": 64, "hash_id_scope": "local",
        "requests": [
            {"type": "n", "t": 0, "api_time": 0.1, "model": "source-model", "in": 1, "out": 0, "hash_ids": [10]},
            {"type": "n", "t": 1, "api_time": 0.1, "model": "source-model", "in": 1, "out": 2, "hash_ids": [10]},
        ],
    }) + "\n")
    return source


def text_corpus(tmp_path, tokenizer_path):
    (tokenizer_path / "chat_template.jinja").write_text(
        "{% for message in messages %}{{ message.role }} {{ message.content }} "
        "{% endfor %}{% if add_generation_prompt %}assistant{% endif %}"
    )
    path = tmp_path / "corpus.txt"
    path.write_text("sample words " * 100)
    return str(path)


async def test_agentx_zero_output_retains_source_zero_sends_one_and_preserves_measured_usage(tmp_path, tokenizer_path):
    output = tmp_path / "prepared"
    manifest = prepare_trace({
        "source": "agentx", "source_revision": "test-records", "input": str(source_file(tmp_path)),
        "root_interval_s": 1, "mode": "causal", "text_corpus": text_corpus(tmp_path, tokenizer_path),
        "model": {"path": str(tokenizer_path), "context_tokens": 16},
    }, tmp_path, output)
    rows = pq.read_table(output / "data.parquet").to_pylist()
    assert manifest["version"] == 3 and manifest["rows"] == 2
    assert manifest["output_token_adjustments"] == {"agentx_min_output_tokens": 1}
    assert [row["source_output_tokens"] for row in rows] == [0, 2]
    assert [row["requested_output_tokens"] for row in rows] == [1, 2]
    assert all(row["artifact_version"] == 3 and "output_tokens" not in row for row in rows)
    assert json.loads(rows[0]["metadata_json"])["adjustment_reason"] == "agentx_min_output_tokens"
    assert "adjustment_reason" not in json.loads(rows[1]["metadata_json"])
    received = []

    async def complete(request):
        body = await request.json()
        received.append(body)
        return web.json_response({
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "x"}, "finish_reason": "length"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": body["max_tokens"]},
        })

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    async with TestServer(app) as server:
        config = {"name": "agentx-zero-output", "pipeline": {
            "loader": {"plugin": "hf-datasets", "settings": {
                "dataset": "parquet", "split": "train", "data_files": str(output / "data.parquet")}},
            "normalization": {"plugin": "agentx", "settings": {}},
            "selector": {"plugin": "trace-causal", "settings": {}},
            "executor": {"plugin": "openai-chat", "settings": {
                "base_url": str(server.make_url("")).rstrip("/"), "model": "mock", "stream": False}},
            "scheduler": {"plugin": "trace-causal", "settings": {
                "max_active_sessions": 1, "max_concurrency": 1, "time_scale": 1000}},
            "metrics": {"plugin": "standard", "settings": {}},
            "saver": {"plugin": "sqlite", "settings": {"path": str(tmp_path / "result.sqlite")}},
            "exporter": {},
        }}
        run = await Coordinator().execute(config, base_dir=tmp_path)

    assert run.status == "succeeded"
    assert [body["max_tokens"] for body in received] == [1, 2]
    assert [body["messages"] for body in received] == [json.loads(row["request_json"])["messages"] for row in rows]
    reader = SQLiteResultReader(Path(run.artifacts["database"]))
    records = list(reader.iter_turn_records(run.id))
    assert [record["reference_output_tokens"] for record in records] == [0, 2]
    assert [record["requested_output_tokens"] for record in records] == [1, 2]
    assert all(record["metadata"]["reference_output_source"] == "dataset_count" for record in records)
    assert [record["usage"]["completion_tokens"] for record in records] == [1, 2]
    assert all(record["status"] == "succeeded" for record in records)


def test_agentx_adjusted_output_still_respects_context_capacity(tmp_path, tokenizer_path):
    output = tmp_path / "too-small"
    with pytest.raises(ValueError, match="input plus requested output exceeds context_tokens"):
        prepare_trace({
            "source": "agentx", "source_revision": "test-records", "input": str(source_file(tmp_path)),
            "root_interval_s": 1, "mode": "causal", "text_corpus": text_corpus(tmp_path, tokenizer_path),
            "model": {"path": str(tokenizer_path), "context_tokens": 1},
        }, tmp_path, output)
    assert not output.exists()
