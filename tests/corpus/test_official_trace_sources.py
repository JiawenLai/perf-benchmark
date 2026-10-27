import hashlib
import json
import os
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from perf_benchmark.corpus.trace_servegen import _distribution, _image_payload
from perf_benchmark.corpus.trace_sources import source_requests
from perf_benchmark.corpus.trace_prepare import prepare_trace
from perf_benchmark.core.tokenization import ModelTokenizer
from perf_benchmark._native import TraceHashInflator


def samples():
    value = os.environ.get("PERF_BENCHMARK_OFFICIAL_TRACE_SAMPLES")
    if not value:
        pytest.skip("official trace samples are external; set PERF_BENCHMARK_OFFICIAL_TRACE_SAMPLES")
    return Path(value)


def inflator(block_size, *, cache_max_bytes=4 * 1024**3):
    root = samples() / "qwen-tokenizer"
    sampler = TraceHashInflator(str(root / "tokenizer.json"), str(root / "tokenizer_config.json"),
                               block_size, 2, 128, cache_max_bytes, 0)
    sampler.set_scope("dataset")
    return sampler


@pytest.mark.parametrize("source,name,block", [
    ("qwen-bailian", "qwen_a.sample.txt", 16),
    ("qwen-bailian", "qwen_b.sample.txt", 16),
    ("qwen-bailian", "qwen_thinking.sample.txt", 16),
    ("qwen-bailian", "qwen_coder.sample.txt", 16),
    ("mooncake", "mooncake_conversation.sample.txt", 512),
    ("mooncake", "mooncake_toolagent.sample.txt", 512),
    ("mooncake", "mooncake_synthetic.sample.txt", 512),
])
def test_official_hash_trace_schema_and_time(tmp_path, source, name, block):
    file = tmp_path / "source.jsonl"
    file.write_text((samples() / name).read_text())
    rows = list(source_requests(source, file))
    assert rows
    assert rows[0]["metadata"]["source_block_size"] == block
    assert rows[0]["created"] == "1970-01-01T00:00:00+00:00"
    assert len(rows[0]["hashes"]) == (rows[0]["input"] + block - 1) // block


def test_trace_preparation_requires_source_revision_and_publishes_nothing(tmp_path):
    root = samples()
    source = tmp_path / "source.jsonl"
    source.write_text((root / "qwen_a.sample.txt").read_text().splitlines()[0] + "\n")
    output = tmp_path / "prepared"
    with pytest.raises(ValueError, match="source_revision"):
        prepare_trace({"source": "qwen-bailian", "input": str(source), "model": {
            "path": str(root / "qwen-tokenizer"), "context_tokens": 32768}}, tmp_path, output)
    assert not output.exists()


def test_invalid_official_hash_length_does_not_publish(tmp_path):
    root = samples()
    row = json.loads((root / "qwen_a.sample.txt").read_text().splitlines()[0])
    row["hash_ids"].pop()
    source = tmp_path / "invalid.jsonl"
    source.write_text(json.dumps(row) + "\n")
    output = tmp_path / "prepared"
    with pytest.raises(ValueError, match="hash_ids count"):
        prepare_trace({"source": "qwen-bailian", "source_revision": "5f7439c51ec248a0c585f7d90a41a6f57773b912",
                       "input": str(source), "model": {"path": str(root / "qwen-tokenizer"),
                       "context_tokens": 32768}}, tmp_path, output)
    assert not output.exists()


@pytest.mark.parametrize("name,schema", [("burst_old.sample.txt", "legacy"), ("burst_new.sample.txt", "v2")])
def test_official_burst_schema(tmp_path, name, schema):
    source = tmp_path / "source.csv"
    source.write_text((samples() / name).read_text())
    rows = list(source_requests("burstgpt", source))
    assert rows and rows[0]["metadata"]["source_schema"] == schema
    assert (rows[0]["source_session"] is not None) == (schema == "v2")


@pytest.mark.parametrize("name", ["azure_code.sample.txt", "azure_conv.sample.txt"])
def test_official_azure_week_release(tmp_path, name):
    source = tmp_path / "source.csv"
    source.write_text((samples() / name).read_text())
    rows = list(source_requests("azure-2024", source))
    assert rows and rows[0]["created"].startswith("2024-05")


def test_official_agentx_nested_graph_and_local_hashes():
    rows = list(source_requests("agentx", samples() / "agentx.sample.json", root_interval_s=1, mode="causal"))
    assert rows and any("/" in row["metadata"]["source_branch_id"] for row in rows)
    assert len({row["hash_scope"] for row in rows}) == 20
    assert all(row["metadata"]["source_block_size"] == 64 and row["causal"] for row in rows)
    assert any(row["causal"]["dependencies"] for row in rows
               if "/" in row["metadata"]["source_branch_id"])


def test_agentx_prepared_corpus_blocks_are_root_local(tmp_path):
    root = samples()
    records = json.loads((root / "agentx.sample.json").read_text())["rows"][:2]
    assert records[0]["row"]["requests"][0]["hash_ids"][0] == records[1]["row"]["requests"][0]["hash_ids"][0]
    source = tmp_path / "agentx.jsonl"
    with source.open("w") as stream:
        for record in records:
            row = dict(record["row"])
            row["requests"] = row["requests"][:1]
            stream.write(json.dumps(row) + "\n")
    output = tmp_path / "prepared"
    corpus = tmp_path / "corpus.txt"
    corpus.write_text(" ".join(f"word{index}" for index in range(3000)))
    prepare_trace({"source": "agentx", "source_revision": "8fecd2fc56694469f758f0afbbb6335ad3043740",
                   "input": str(source), "root_interval_s": 1.0, "mode": "causal",
                   "text_corpus": str(corpus),
                   "model": {"path": str(root / "qwen-tokenizer"), "context_tokens": 32768}}, tmp_path, output)
    rows = pq.read_table(output / "data.parquet").to_pylist()
    assert len(rows) == 2
    assert rows[0]["source_session_id"] != rows[1]["source_session_id"]
    messages = [json.loads(row["request_json"])["messages"] for row in rows]
    assert messages[0] != messages[1]
    tokenizer = ModelTokenizer(root / "qwen-tokenizer")
    assert [len(tokenizer.encode_chat(value)) for value in messages] == [row["input_tokens"] for row in rows]


def test_mooncake_512_token_blocks_prepare_exact_length(tmp_path):
    root = samples()
    source = tmp_path / "toolagent.jsonl"
    source.write_text((root / "mooncake_toolagent.sample.txt").read_text().splitlines()[0] + "\n")
    output = tmp_path / "prepared"
    prepare_trace({"source": "mooncake", "source_revision": "7faef38bc5e62460d7a6ece2711864c45c18043c",
                   "input": str(source), "model": {"path": str(root / "qwen-tokenizer"),
                   "context_tokens": 32768}}, tmp_path, output)
    row = pq.read_table(output / "data.parquet").to_pylist()[0]
    prompt = json.loads(row["request_json"])["prompt"]
    assert len(ModelTokenizer(root / "qwen-tokenizer").encode(prompt)) == row["input_tokens"]


def test_preparation_seed_is_effective_worker_stable_and_provenance_is_actual(tmp_path):
    root = samples()
    source = tmp_path / "selected.jsonl"
    source.write_text((root / "qwen_a.sample.txt").read_text().splitlines()[0] + "\n")
    config = {"source": "qwen-bailian", "input": str(source), "source_revision": "selected-release",
              "seed": 123, "workers": 1, "queue_capacity": 1,
              "model": {"path": str(root / "qwen-tokenizer"), "context_tokens": 32768}}
    first = tmp_path / "first"
    manifest = prepare_trace(config, tmp_path, first)
    assert manifest["upstream"] == {"uri": source.resolve().as_uri(), "declared_revision": "selected-release"}
    assert manifest["inputs"] == [{"path": str(source.resolve()), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}]
    assert manifest["hash_block_sampling"] == "scoped_seeded_v1"
    assert manifest["hash_generator"]["key"] == ["seed", "hash_scope", "hash_id", "block_tokens"]
    second = tmp_path / "second"
    upstream_uri = "https://example.org/actual-selected-trace"
    declared = prepare_trace({**config, "workers": 4, "queue_capacity": 16, "source_uri": upstream_uri}, tmp_path, second)
    assert declared["upstream"]["uri"] == upstream_uri
    first_rows = pq.read_table(first / "data.parquet").to_pylist()
    assert pq.read_table(second / "data.parquet").to_pylist() == first_rows
    third = tmp_path / "third"
    prepare_trace({**config, "seed": 124}, tmp_path, third)
    assert pq.read_table(third / "data.parquet").to_pylist()[0]["request_json"] != first_rows[0]["request_json"]


def test_servegen_parameter_files_are_not_requests_and_distributions_are_literals(tmp_path):
    source = tmp_path / "chunk-0-trace.csv"
    source.write_text((samples() / "servegen_language.sample.txt").read_text())
    with pytest.raises(ValueError, match="generation parameters"):
        list(source_requests("servegen", source))
    for name in ("language", "reason", "mm"):
        raw = json.loads((samples() / f"servegen_{name}_dataset.json").read_text())
        field = next(iter(next(value for value in raw.values() if value).values()))
        distribution = _distribution(field)
        assert sum(distribution) == pytest.approx(1)
    with pytest.raises((ValueError, SyntaxError)):
        _distribution("__import__('os').system('false')")


def test_official_hashed_conversations_have_session_turn_structure():
    conversations = json.loads((samples() / "servegen_conversations.sample.txt").read_text())
    assert conversations and isinstance(conversations[0], list)
    assert {"input_token_count", "output_token_count", "input_tokens", "output_tokens"} <= conversations[0][0].keys()
    first = conversations[0][0]
    assert len(first["input_tokens"]) not in {
        (first["input_token_count"] + block - 1) // block for block in (16, 64, 512)}


def test_hashed_conversation_preparation_preserves_turn_dependency(tmp_path):
    root = samples()
    conversation = json.loads((root / "servegen_conversations.sample.txt").read_text())[0]
    source = tmp_path / "conversation.json"
    source.write_text(json.dumps([conversation]))
    output = tmp_path / "prepared"
    prepare_trace({"source": "servegen", "mode": "hashed-conversations", "input": str(source),
                   "model": {"path": str(root / "qwen-tokenizer"), "context_tokens": 32768}}, tmp_path, output)
    rows = pq.read_table(output / "data.parquet").to_pylist()
    assert len(rows) == len(conversation)
    assert rows[0]["session_id"] == rows[1]["session_id"]
    assert json.loads(rows[1]["causal_json"])["dependencies"] == [
        {"node_id": rows[0]["turn_id"], "event": "completed", "delay_ns": None}]
    assert "trace-causal" in (output / "input.yaml").read_text()


def test_official_bailian_reuses_hash_blocks_without_chaining():
    rows = [json.loads(line) for line in (samples() / "qwen_a.sample.txt").read_text().splitlines()]
    first, repeated = rows[0], rows[2]
    common = 0
    for left, right in zip(first["hash_ids"], repeated["hash_ids"]):
        if left != right:
            break
        common += 1
    assert common >= 2
    sampler = inflator(16)
    try:
        left = sampler.inflate(first["input_length"], first["hash_ids"])
        right = sampler.inflate(repeated["input_length"], repeated["hash_ids"])
        tokenizer = ModelTokenizer(samples() / "qwen-tokenizer")
        assert tokenizer.encode(left)[:common * 16] == tokenizer.encode(right)[:common * 16]
        assert sampler.stats()[0] >= common
    finally:
        sampler.close()


@pytest.mark.parametrize("block_size", [16, 64, 512])
def test_sampled_block_joins_keep_exact_token_count(block_size):
    tokenizer = ModelTokenizer(samples() / "qwen-tokenizer")
    sampler = inflator(block_size)
    try:
        next_hash = 20_000
        for length in (block_size, block_size + 1, 2 * block_size - 1, 2 * block_size, 200_000):
            hashes = list(range(next_hash, next_hash + (length + block_size - 1) // block_size))
            next_hash += len(hashes)
            prompt = sampler.inflate(length, hashes)
            assert len(tokenizer.encode(prompt)) == length
    finally:
        sampler.close()


def test_partial_and_full_blocks_have_independent_stable_cache_entries():
    sampler = inflator(16)
    try:
        tokenizer = ModelTokenizer(samples() / "qwen-tokenizer")
        partial = sampler.inflate(4, [42])
        full = sampler.inflate(16, [42])
        assert len(tokenizer.encode(partial)) == 4
        assert len(tokenizer.encode(full)) == 16
        assert sampler.inflate(4, [42]) == partial
        assert sampler.inflate(16, [42]) == full
        assert sampler.stats()[2] == 1
    finally:
        sampler.close()


def test_partial_generation_preserves_full_hash_content():
    sampler = inflator(16)
    try:
        first = sampler.inflate(16, [42])
        assert sampler.inflate(16, [42]) == first
        sampler.inflate(4, [42])
        assert sampler.inflate(16, [42]) == first
    finally:
        sampler.close()


def test_native_inflator_releases_threads_on_close():
    sampler = inflator(16)
    sampler.inflate(16, [1])
    sampler.close()
    sampler.close()
    with pytest.raises(ValueError, match="closed"):
        sampler.inflate(16, [2])


def test_native_inflator_rejects_tokenizers_without_stable_special_boundary(tmp_path):
    root = samples() / "qwen-tokenizer"
    definition = json.loads((root / "tokenizer.json").read_text())
    for token in definition["added_tokens"]:
        token["special"] = False
    wrong = tmp_path / "tokenizer.json"
    wrong.write_text(json.dumps(definition))
    with pytest.raises(ValueError, match="special token"):
        TraceHashInflator(str(wrong), str(root / "tokenizer_config.json"), 16, 2, 128, 4 * 1024**3, 0)


def test_cache_budget_failure_does_not_publish(tmp_path):
    root = samples()
    source = tmp_path / "source.jsonl"
    source.write_text((root / "qwen_a.sample.txt").read_text().splitlines()[0] + "\n")
    output = tmp_path / "prepared"
    with pytest.raises(ValueError, match="cache_max_bytes"):
        prepare_trace({"source": "qwen-bailian", "source_revision": "5f7439c51ec248a0c585f7d90a41a6f57773b912",
                       "input": str(source), "cache_max_bytes": 1,
                       "model": {"path": str(root / "qwen-tokenizer"), "context_tokens": 32768}}, tmp_path, output)
    assert not output.exists()


def test_producer_failure_does_not_publish(tmp_path, monkeypatch):
    import perf_benchmark._native as native

    root = samples()
    source = tmp_path / "source.jsonl"
    source.write_text((root / "qwen_a.sample.txt").read_text().splitlines()[0] + "\n")
    output = tmp_path / "prepared"
    closed = []

    class FailingProducer:
        def __init__(self, *args):
            self.inner = TraceHashInflator(*args)

        def inflate(self, length, hashes):
            raise ValueError("trace block producer failed")

        def set_scope(self, scope):
            self.inner.set_scope(scope)

        def close(self):
            closed.append(True)
            self.inner.close()

    monkeypatch.setattr(native, "TraceHashInflator", FailingProducer)
    with pytest.raises(ValueError, match="producer failed"):
        prepare_trace({"source": "qwen-bailian", "source_revision": "5f7439c51ec248a0c585f7d90a41a6f57773b912",
                       "input": str(source), "model": {"path": str(root / "qwen-tokenizer"),
                       "context_tokens": 32768}}, tmp_path, output)
    assert closed == [True]
    assert not output.exists()


def test_mm_image_payload_is_sendable_png_with_separate_processor_count():
    pytest.importorskip("PIL")
    class ImageProcessor:
        merge_size = 2
        def __call__(self, *, images, return_tensors):
            assert images.width > 0 and return_tensors == "np"
            return {"image_grid_thw": [[1, 14, 14]]}
    class Processor:
        image_processor = ImageProcessor()
    uri, local_tokens = _image_payload(128, Processor())
    assert uri.startswith("data:image/png;base64,")
    assert local_tokens == 49


@pytest.mark.parametrize("endpoint", ["chat", "responses"])
def test_official_mm_image_parameters_generate_sendable_images(tmp_path, monkeypatch, endpoint):
    pytest.importorskip("PIL")
    pytest.importorskip("scipy")
    from transformers import AutoProcessor
    root = samples()
    repo = next(root.glob("ServeGen-d70c8b2d5bc45f4b60a146fbc43dc5523f871c8b"))
    pair = tmp_path / "pair"
    pair.mkdir()
    for name in ("chunk-0-trace.csv", "chunk-0-dataset.json"):
        (pair / name).symlink_to(repo / "data/multimodal/mm-image" / name)
    processor_path = tmp_path / "processor"
    processor_path.mkdir()
    class ImageProcessor:
        merge_size = 2
        def __call__(self, *, images, return_tensors):
            return {"image_grid_thw": [[1, 14, 14]]}
    class Processor:
        image_processor = ImageProcessor()
    monkeypatch.setattr(AutoProcessor, "from_pretrained", lambda *args, **kwargs: Processor())
    prepare_trace({"source": "servegen", "input": str(pair), "model": {"path": str(root / "qwen-tokenizer"),
        "context_tokens": 32768}, "seed": 7, "servegen": {"repo": str(repo), "category": "multimodal",
        "model": "mm-image", "duration_s": 600, "rate_scale": 0.01, "endpoint": endpoint,
        "processor_path": str(processor_path)}}, tmp_path, tmp_path / "prepared")
    rows = pq.read_table(tmp_path / "prepared/data.parquet").to_pylist()
    assert rows
    for row in rows:
        request = json.loads(row["request_json"])
        image = (request["input"][0]["content"][1] if endpoint == "responses"
                 else request["messages"][0]["content"][1])
        uri = image["image_url"] if endpoint == "responses" else image["image_url"]["url"]
        assert image["type"] == ("input_image" if endpoint == "responses" else "image_url")
        assert uri.startswith("data:image/png;base64,")
        metadata = json.loads(row["metadata_json"])
        assert metadata["target_image_tokens"] and metadata["processor_image_tokens"] == [49]
