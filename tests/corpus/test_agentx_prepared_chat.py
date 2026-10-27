"""Prepared AgentX snapshots retain source counts and count the sent Chat template."""

import json

import pyarrow.parquet as pq
import pytest

from perf_benchmark.core.tokenization import ModelTokenizer
from perf_benchmark.corpus.trace_prepare import prepare_trace


@pytest.fixture
def preparation(tmp_path, tokenizer_path):
    (tokenizer_path / "chat_template.jinja").write_text(
        "{% for message in messages %}{{ message.role }} {{ message.content }} "
        "{% endfor %}{% if add_generation_prompt %}assistant{% endif %}"
    )
    corpus = tmp_path / "corpus.txt"
    corpus.write_text("one two three four five six seven eight nine ten " * 100)
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps({
        "id": "sample", "models": ["model"], "block_size": 64, "hash_id_scope": "local",
        "requests": [
            {"type": "n", "t": index, "api_time": 0.1, "model": "model",
             "in": 64, "out": index, "hash_ids": [index]}
            for index in range(5)
        ],
    }) + "\n")
    return {
        "source": "agentx", "source_revision": "test", "input": str(source),
        "text_corpus": str(corpus), "root_interval_s": 1, "mode": "causal", "seed": 42,
        "model": {"path": str(tokenizer_path), "context_tokens": 4096},
    }


def test_preparation_counts_full_chat_in_bounded_batches_and_retains_source(tmp_path, preparation, monkeypatch):
    batches = []
    original = ModelTokenizer.count_chat_batch

    def count(self, conversations):
        batches.append(len(conversations))
        return original(self, conversations)

    monkeypatch.setattr(ModelTokenizer, "count_chat_batch", count)
    output = tmp_path / "prepared"
    manifest = prepare_trace(preparation, tmp_path, output)
    rows = pq.read_table(output / "data.parquet").to_pylist()
    tokenizer = ModelTokenizer(preparation["model"]["path"])
    assert batches == [4, 1]
    assert manifest["version"] == 3
    assert len(manifest["inputs"]) == 2
    for row in rows:
        messages = json.loads(row["request_json"])["messages"]
        metadata = json.loads(row["metadata_json"])
        assert row["artifact_version"] == 3 and row["input_kind"] == "chat"
        assert row["input_tokens"] == len(tokenizer.encode_chat(messages))
        assert metadata["source_input_tokens"] == 64
        assert metadata["input_token_count_method"] == "local_chat_template"
    assert [row["requested_output_tokens"] for row in rows] == [1, 1, 2, 3, 4]


def test_chat_template_overhead_is_included_in_context_limit(tmp_path, preparation):
    preparation["model"]["context_tokens"] = 65
    output = tmp_path / "overflow"
    with pytest.raises(ValueError, match="input plus requested output exceeds context_tokens"):
        prepare_trace(preparation, tmp_path, output)
    assert not output.exists()


def test_agentx_requires_explicit_text_corpus(tmp_path, preparation):
    del preparation["text_corpus"]
    with pytest.raises(ValueError, match="text_corpus"):
        prepare_trace(preparation, tmp_path, tmp_path / "missing")


def test_other_sources_reject_agentx_text_corpus(tmp_path, preparation):
    preparation["source"] = "qwen-bailian"
    with pytest.raises(ValueError, match="text_corpus"):
        prepare_trace(preparation, tmp_path, tmp_path / "invalid")


@pytest.mark.parametrize("key", ["workers", "queue_capacity", "cache_max_bytes"])
def test_agentx_rejects_obsolete_random_inflator_settings(tmp_path, preparation, key):
    preparation[key] = 1
    with pytest.raises(ValueError, match="AgentX does not use"):
        prepare_trace(preparation, tmp_path, tmp_path / "obsolete")


def test_counting_budget_flushes_before_reading_more_large_snapshots():
    from perf_benchmark.corpus.trace_prepare import _counted_agentx_requests

    seen, batches = [], []

    class Tokenizer:
        def count_chat_batch(self, conversations):
            batches.append((len(conversations), len(seen)))
            return [7] * len(conversations)

    def entries():
        for index in range(3):
            seen.append(index)
            yield {"input": 600_000, "metadata": {},
                   "request": {"messages": [{"role": "user", "content": "small test body"}]}}

    rows = list(_counted_agentx_requests(entries(), Tokenizer()))
    assert batches == [(1, 2), (1, 3), (1, 3)]
    assert [row["input"] for row in rows] == [7, 7, 7]
    assert all(row["metadata"]["source_input_tokens"] == 600_000 for row in rows)
