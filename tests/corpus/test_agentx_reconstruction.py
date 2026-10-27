import json
from pathlib import Path

import pytest

from perf_benchmark.corpus.agentx_reconstruction import _Chat, _Text, _assistant_caps, agentx_requests


ORACLE = json.loads((Path(__file__).parent / "fixtures/agentx_reconstruction_official.json").read_text())


class NumberTokenizer:
    def encode(self, text):
        return [int(word) for word in text.split()]

    def decode(self, tokens):
        return " ".join(str(token) for token in tokens)


@pytest.mark.parametrize("case", ORACLE["cases"], ids=lambda case: case["name"])
def test_recorded_official_geometry_oracle(case):
    text = _Text(list(range(10_000)), ORACLE["seed"], case["root_scope"])
    chat = _Chat(NumberTokenizer(), text)
    caps = _assistant_caps(case["requests"])
    assert caps == case["assistant_block_caps"]
    previous = None
    for request, expected, cap in zip(case["requests"], case["turns"], caps, strict=True):
        messages, reset = chat.build(request, previous, seed=expected["partial_tail_seed"],
                                    tool_tokens=case["tool_tokens"], system_tokens=case["system_tokens"], cap=cap)
        assert messages == expected["snapshot_messages"]
        assert reset == expected["reset_context"]
        previous = request


def test_official_chat_snapshot_preserves_source_facts(tmp_path):
    source = tmp_path / "trace.jsonl"
    source.write_text(json.dumps({
        "id": "root-a", "models": ["m"], "block_size": 64, "hash_id_scope": "local",
        "requests": [{"type": "n", "model": "m", "t": 0, "api_time": 1,
                      "in": 64, "out": 16, "hash_ids": [0]}],
    }) + "\n")
    corpus = tmp_path / "corpus.txt"
    corpus.write_text(" ".join(["7"] * 128))
    entries = list(agentx_requests(source, root_interval_s=1, mode="causal",
                                  tokenizer=NumberTokenizer(), text_corpus=corpus, seed=42))
    assert len(entries) == 1
    assert entries[0]["kind"] == "chat"
    assert entries[0]["request"] == {"messages": [{"role": "user", "content": " ".join(["7"] * 64)}]}
    assert (entries[0]["input"], entries[0]["output"]) == (64, 16)
    assert entries[0]["metadata"]["source_request_path"] == [0]


def test_duplicate_root_identity_fails(tmp_path):
    source = tmp_path / "trace.jsonl"
    row = {"id": "same", "models": ["m"], "block_size": 64, "hash_id_scope": "local",
           "requests": [{"type": "n", "model": "m", "t": 0, "api_time": 1,
                         "in": 64, "out": 16, "hash_ids": [0]}]}
    source.write_text((json.dumps(row) + "\n") * 2)
    corpus = tmp_path / "corpus.txt"
    corpus.write_text(" ".join(["7"] * 128))
    with pytest.raises(ValueError, match="duplicate AgentX root"):
        list(agentx_requests(source, root_interval_s=1, mode="timeline",
                            tokenizer=NumberTokenizer(), text_corpus=corpus, seed=42))


def test_insufficient_custom_corpus_fails_instead_of_truncating():
    text = _Text(list(range(64)), 42, "root-a")
    with pytest.raises(ValueError, match="shorter"):
        text.partial(65, "root-a:turn_0:partial_tail")


def test_offset_eviction_preserves_content_and_scope_identity():
    corpus = list(range(10_000))
    text = _Text(corpus, 42, "root-a")
    before = text.blocks([0])
    for value in range(1, 8194):
        text.blocks([value])
    assert len(text.offsets) == 8192
    assert 0 not in text.offsets
    assert text.blocks([0]) == before
    assert _Text(corpus, 42, "root-b").blocks([0]) != before
    assert _Text(corpus, 43, "root-a").blocks([0]) != before


def test_returned_snapshot_does_not_mutate_when_history_advances():
    case = next(case for case in ORACLE["cases"] if case["name"] == "incremental_response_coverage")
    chat = _Chat(NumberTokenizer(), _Text(list(range(10_000)), 42, "root-a"))
    first, second = case["requests"][:2]
    snapshot, _ = chat.build(first, None, seed="root-a:turn_0:partial_tail")
    saved = json.loads(json.dumps(snapshot))
    chat.build(second, first, seed="root-a:turn_1:partial_tail")
    assert snapshot == saved
