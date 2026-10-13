from aiohttp import web
from aiohttp.test_utils import TestServer
import shutil
import pyarrow.parquet as pq
import pytest
import yaml

from perf_benchmark.core.tokenization import ModelTokenizer
from perf_benchmark.corpus import cache, service
from perf_benchmark.corpus.common import read_yaml
from perf_benchmark.corpus.compare import compare_profiles
from perf_benchmark.corpus.generation import generate
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader

from .test_workloads import benchmark_config, model as model, offline as offline, produce


def workload(model, mode, **changes):
    lengths = {"input": {"method": "uniform", "min": 8, "max": 16}} if mode == "embedding" else {
        "query_tokens": 4, "document_tokens": {"method": "uniform", "min": 8, "max": 16},
    }
    return {"model": model, "mode": mode, "sessions": 4, "seed": 42, "input_items": 3, **lengths, **changes}


@pytest.mark.parametrize("mode", ["embedding", "rerank"])
async def test_text_generation_reproducibility_counts_and_cache(tmp_path, model, offline, monkeypatch, mode):
    monkeypatch.setattr(cache, "cache_root", lambda: tmp_path / "cache")
    value = workload(model, mode)
    first = await produce(tmp_path, value, "first")
    rows = pq.read_table(first / "data.parquet").to_pylist()
    tokenizer = ModelTokenizer(model["path"])
    lengths = pq.read_table(first / "profile" / "lengths.parquet").to_pylist()
    for row, counts in zip(rows, lengths, strict=True):
        texts = row["input"] if mode == "embedding" else [row["query"], *row["documents"]]
        actual = [len(tokenizer.encode(text)) for text in texts]
        assert counts["text_tokens"] == actual
        assert row["input_tokens"] == counts["input_tokens"] == sum(actual)
        assert "requested_output_tokens" not in row and "messages" not in row
    manifest = read_yaml(first / "manifest.yaml")
    assert manifest["validation"]["exact_input_lengths"] is False
    assert manifest["validation"]["service_input_tokens"] == "not_run"
    assert read_yaml(first / "input.yaml")["normalization"]["plugin"] == mode
    with pytest.raises(ValueError, match="Chat profiles"):
        compare_profiles(first / "profile", first / "profile")
    with pytest.raises(ValueError, match="algorithm"):
        await produce(tmp_path, {"model": model, "mode": "profile", "sessions": 1,
                                 "profile": str(first / "profile")}, "invalid-profile")
    original = service.generate
    monkeypatch.setattr(service, "generate", lambda *args: pytest.fail("cache hit regenerated inputs"))
    second = await produce(tmp_path, value, "second")
    assert (first / "data.parquet").read_bytes() == (second / "data.parquet").read_bytes()
    monkeypatch.setattr(service, "generate", original)
    third = await produce(tmp_path, workload(model, mode, seed=43), "third")
    assert pq.read_table(third / "data.parquet").to_pylist() != rows


@pytest.mark.parametrize("mode", ["embedding", "rerank"])
async def test_generated_text_inputs_execute_and_preserve_sqlite_facts(tmp_path, model, mode):
    dataset = await produce(tmp_path, workload(model, mode), mode)
    received = []

    async def handle(request):
        body = await request.json()
        received.append(body)
        assert body["model"] == "mock" and "max_tokens" not in body and "messages" not in body
        if mode == "embedding":
            return web.json_response({"data": [{"index": i, "embedding": [0.1, 0.2]} for i in range(3)],
                                      "usage": {"prompt_tokens": 999, "total_tokens": 999}})
        return web.json_response({"results": [{"index": i, "relevance_score": 0.5} for i in range(3)]})

    app = web.Application()
    app.router.add_post("/v1/embeddings" if mode == "embedding" else "/v1/rerank", handle)
    database = tmp_path / "run.sqlite"
    async with TestServer(app) as server:
        config = benchmark_config(dataset, database, str(server.make_url("")))
        config["pipeline"].update(read_yaml(dataset / "input.yaml"))
        config["pipeline"]["executor"]["plugin"] = "openai-embeddings" if mode == "embedding" else "rerank"
        run = await Coordinator().execute(config, base_dir=dataset)
    assert run.status == "succeeded" and len(received) == 4
    rows = tuple(SQLiteResultReader(database).iter_turn_records(run.id))
    assert len(rows) == 4
    for row in rows:
        assert row["measurements"]["request"]["profile"]["input_items"] == 3
        assert row["metrics"]["e2e"]["availability"] == "available"
        assert row["metrics"]["ttft"]["availability"] == "unavailable"
        assert "completion_tokens" not in row["usage"]
        if mode == "embedding":
            assert row["usage"]["prompt_tokens"] == 999 != row["estimated_input_tokens"]


@pytest.mark.parametrize("changes", [{"input_items": True}, {"input_items": 0}, {"output_tokens": 8},
                                      {"output_policy": "fixed"}, {"input": 0}, {"sessions": 0}])
def test_invalid_text_workload_configuration(tmp_path, model, changes):
    with pytest.raises(ValueError):
        generate(workload(model, "embedding", **changes), ModelTokenizer(model["path"]), tmp_path)


@pytest.mark.parametrize("mode", ["embedding", "rerank"])
async def test_text_context_failure_is_not_published(tmp_path, model, mode):
    value = workload({**model, "context_tokens": 2}, mode)
    with pytest.raises(ValueError, match="context_tokens"):
        await produce(tmp_path, value, "invalid")
    assert not (tmp_path / "invalid").exists()


async def test_cache_does_not_reuse_a_different_tokenizer_location(tmp_path, model, monkeypatch):
    monkeypatch.setattr(cache, "cache_root", lambda: tmp_path / "cache")
    value = workload({**model, "path": "model"}, "embedding")
    for name in ("a", "b"):
        base = tmp_path / name
        base.mkdir()
        shutil.copytree(model["path"], base / "model")
        (base / "generate.yaml").write_text(yaml.safe_dump(value))
    await service.execute("generate", tmp_path / "a" / "generate.yaml", tmp_path / "first")
    shutil.rmtree(tmp_path / "a" / "model")
    result = await service.execute("generate", tmp_path / "b" / "generate.yaml", tmp_path / "second")
    assert result["cache_hit"] is False
    binding = read_yaml(tmp_path / "second" / "input.yaml")
    assert binding["normalization"]["settings"]["tokenizer_path"] == str(tmp_path / "b" / "model")
