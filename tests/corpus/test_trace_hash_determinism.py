"""Offline hash-generation guarantees, independent of external trace samples."""
from contextlib import closing
import json

import pytest
from tokenizers import AddedToken, Tokenizer, decoders, models, pre_tokenizers, trainers

from perf_benchmark._native import TraceHashInflator


@pytest.fixture
def tokenizer_files(tmp_path):
    tokenizer = Tokenizer(models.BPE())
    tokenizer.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
    tokenizer.decoder = decoders.ByteLevel()
    tokenizer.train_from_iterator([
        "alpha beta gamma delta epsilon one two three four five six seven eight nine ten",
        "the quick brown fox jumps over the lazy dog. Intelligence needs accurate facts.",
        "中文字符 tokenizer boundary reproducible examples 0123456789 " * 10,
    ], trainers.BpeTrainer(vocab_size=384, initial_alphabet=pre_tokenizers.ByteLevel.alphabet()))
    tokenizer.add_special_tokens([AddedToken("<|boundary|>", special=True)])
    tokenizer.save(str(tmp_path / "tokenizer.json"))
    (tmp_path / "tokenizer_config.json").write_text(json.dumps({
        "tokenizer_class": "PreTrainedTokenizerFast", "eos_token": "<|boundary|>",
    }))
    return tmp_path, tokenizer


def inflator(path, *, seed=7, workers=2, capacity=2):
    sampler = TraceHashInflator(str(path / "tokenizer.json"), str(path / "tokenizer_config.json"),
                               16, workers, capacity, 1024**2, seed)
    sampler.set_scope("root-a")
    return sampler


@pytest.mark.parametrize("workers,capacity", [(1, 1), (2, 2), (4, 16)])
def test_hash_content_is_stable_across_workers_cache_order_and_scope_revisit(tokenizer_files, workers, capacity):
    path, tokenizer = tokenizer_files
    with closing(inflator(path, workers=1, capacity=1)) as reference:
        expected = reference.inflate(48, [10, 20, 30])
        expected_tail = reference.inflate(21, [10, 20])
    with closing(inflator(path, workers=workers, capacity=capacity)) as sampler:
        sampler.inflate(16, [30])
        assert sampler.inflate(21, [10, 20]) == expected_tail
        assert sampler.inflate(48, [10, 20, 30]) == expected
        sampler.set_scope("root-b")
        assert sampler.inflate(48, [10, 20, 30]) != expected
        sampler.set_scope("root-a")
        assert sampler.inflate(48, [10, 20, 30]) == expected
    assert len(tokenizer.encode(expected, add_special_tokens=False).ids) == 48
    assert len(tokenizer.encode(expected_tail, add_special_tokens=False).ids) == 21


def test_seed_changes_content_and_shared_full_hash_prefix_is_exact(tokenizer_files):
    path, tokenizer = tokenizer_files
    with closing(inflator(path, seed=7)) as left, closing(inflator(path, seed=8)) as other:
        first = left.inflate(48, [1, 2, 3])
        repeated = left.inflate(39, [1, 2, 4])
        assert first != other.inflate(48, [1, 2, 3])
        assert tokenizer.encode(first).ids[:32] == tokenizer.encode(repeated).ids[:32]


def test_generic_tokenizer_exact_counts_for_full_and_partial_blocks(tokenizer_files):
    path, tokenizer = tokenizer_files
    with closing(inflator(path)) as sampler:
        for length in [1, 2, 3, 4, 15, 16, 17, 31, 32, 33, 256]:
            hashes = list(range((length + 15) // 16))
            prompt = sampler.inflate(length, hashes)
            assert len(tokenizer.encode(prompt, add_special_tokens=False).ids) == length


def test_scope_is_required_and_empty_scope_is_rejected(tokenizer_files):
    path, _ = tokenizer_files
    with closing(TraceHashInflator(str(path / "tokenizer.json"), str(path / "tokenizer_config.json"),
                                  16, 1, 1, 1024**2, 7)) as sampler:
        with pytest.raises(ValueError, match="scope must be set"):
            sampler.inflate(16, [1])
        with pytest.raises(ValueError, match="must not be empty"):
            sampler.set_scope("")


def test_rejected_prompt_cannot_bypass_cache_budget_on_retry(tokenizer_files):
    path, _ = tokenizer_files
    with closing(inflator(path, workers=1, capacity=1)) as reference:
        reference.inflate(16, [1])
        required_bytes = reference.stats()[3]

    with closing(TraceHashInflator(str(path / "tokenizer.json"), str(path / "tokenizer_config.json"),
                                  16, 1, 1, required_bytes - 1, 7)) as sampler:
        sampler.set_scope("root-a")
        for _ in range(3):
            with pytest.raises(ValueError, match="cache exceeded cache_max_bytes"):
                sampler.inflate(16, [1])
