from aiohttp import web
from aiohttp.test_utils import TestServer
import random
import shutil
import numpy as np
import pyarrow.parquet as pq
import pytest
import yaml

from perf_benchmark.core.tokenization import ModelTokenizer
from perf_benchmark.corpus import cache, service
from perf_benchmark.corpus.common import fingerprint, read_yaml
from perf_benchmark.corpus.compare import compare_profiles
from perf_benchmark.corpus.generation import generate
from perf_benchmark.corpus.synthetic import length_sampler
from perf_benchmark.corpus import text_workloads
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader

from .test_workloads import benchmark_config, model as model, offline as offline, produce


def workload(model, mode, **changes):
    lengths = {"input": {"method": "uniform", "min": 8, "max": 16}} if mode == "embedding" else {
        "query_tokens": 4, "document_tokens": {"method": "uniform", "min": 8, "max": 16},
    }
    return {"model": model, "mode": mode, "sessions": 4, "seed": 42, "input_items": 3, **lengths, **changes}


@pytest.mark.parametrize("mode,items", [("embedding", 3), ("rerank", 3), ("embedding", 137), ("rerank", 137)])
@pytest.mark.parametrize("postprocess", [False, True])
def test_text_batches_match_fresh_serial_generation(tmp_path, model, monkeypatch, mode, items, postprocess):
    tokenizer = ModelTokenizer(model["path"])
    if postprocess:
        decode = tokenizer.decode
        monkeypatch.setattr(tokenizer, "decode", lambda ids: decode(ids).replace(" ", ""))
    value = workload(model, mode, sessions=3, input_items=items, seed=-42)
    if mode == "rerank":
        value["query_tokens"] = {"method": "uniform", "min": 3, "max": 7}
    rng = random.Random(value["seed"])
    lengths_rng = np.random.default_rng(int(fingerprint([value["seed"], "lengths"]), 16))
    input_length = length_sampler(value["input" if mode == "embedding" else "document_tokens"], lengths_rng)
    query_length = length_sampler(value["query_tokens"], lengths_rng) if mode == "rerank" else None

    def text(size):
        decoded = tokenizer.decode(rng.choices(tokenizer.ordinary, k=size))
        return decoded, len(tokenizer.encode(decoded))

    expected, expected_lengths = [], []
    for index in range(value["sessions"]):
        query, query_count = text(query_length()) if query_length is not None else (None, 0)
        pairs = [text(input_length()) for _ in range(items)]
        texts, actuals = map(list, zip(*pairs, strict=True))
        total = query_count + sum(actuals)
        payload = {"input": texts} if mode == "embedding" else {"query": query, "documents": texts}
        expected.append({"id": f"session-{index:08d}", "input_tokens": total, **payload})
        expected_lengths.append({"session": index, "input_tokens": total, "input_items": items,
                                 "text_tokens": ([query_count] if query_length is not None else []) + actuals})

    manifests = []
    for batch_texts, batch_tokens in ((1, 1), (5, 43), (128, 65536)):
        monkeypatch.setattr(text_workloads, "_BATCH_TEXTS", batch_texts)
        monkeypatch.setattr(text_workloads, "_BATCH_TOKENS", batch_tokens)
        destination = tmp_path / f"batch-{batch_texts}"
        destination.mkdir()
        manifests.append(generate(value, tokenizer, destination))
        assert pq.read_table(destination / "data.parquet").to_pylist() == expected
        assert pq.read_table(destination / "profile" / "lengths.parquet").to_pylist() == expected_lengths
    assert manifests[0] == manifests[1] == manifests[2]


def test_text_batch_limits_and_sample_order(model, monkeypatch):
    tokenizer = ModelTokenizer(model["path"])
    monkeypatch.setattr(text_workloads, "_BATCH_TEXTS", 3)
    monkeypatch.setattr(text_workloads, "_BATCH_TOKENS", 10)
    batches, decoded, pending = [], [], []
    decode, count_batch = tokenizer.decode, tokenizer.count_batch

    def tracked_decode(ids):
        decoded.append(list(ids))
        pending.append(len(ids))
        return decode(ids)

    def count(texts):
        assert len(texts) == len(pending)
        batches.append(list(pending))
        pending.clear()
        return count_batch(texts)

    monkeypatch.setattr(tokenizer, "decode", tracked_decode)
    monkeypatch.setattr(tokenizer, "count_batch", count)
    sizes = [2, 3, 7, 11, 1, 1, 1, 1]
    actual = list(text_workloads._sample_texts(tokenizer, sizes, random.Random(42)))
    rng = random.Random(42)
    sequences = [rng.choices(tokenizer.ordinary, k=size) for size in sizes]
    assert decoded == sequences
    assert actual == [(decode(ids), len(tokenizer.encode(decode(ids)))) for ids in sequences]
    for batch in batches:
        assert 0 < len(batch) <= 3
        # Only the final text can take a batch beyond its token budget.
        assert sum(batch[:-1]) < 10


@pytest.mark.parametrize("empty_text", [True, False])
def test_text_batches_reject_empty_text_or_encoding(model, monkeypatch, empty_text):
    tokenizer = ModelTokenizer(model["path"])
    monkeypatch.setattr(tokenizer, "decode", lambda ids: "" if empty_text else "a")
    monkeypatch.setattr(tokenizer, "count_batch", lambda texts: [1 if empty_text else 0] * len(texts))
    with pytest.raises(ValueError, match="empty text"):
        list(text_workloads._sample_texts(tokenizer, [1], random.Random(42)))


@pytest.mark.parametrize("mode", ["embedding", "rerank"])
def test_text_batches_preserve_context_failure_order(tmp_path, model, monkeypatch, mode):
    tokenizer = ModelTokenizer(model["path"])
    texts = iter(["a b c", ""] if mode == "embedding" else ["a", "a b c", ""])
    monkeypatch.setattr(tokenizer, "decode", lambda ids: next(texts))
    with pytest.raises(ValueError, match="context_tokens"):
        generate(workload({**model, "context_tokens": 2}, mode, sessions=1, input_items=2), tokenizer, tmp_path)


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
