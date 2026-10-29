"""Qwen3.5 AutoTokenizer keeps the tokenizer.json pretokenize regex.

The historical 16-prompt totals stay outside this test: service usage 8529,
local file-rule 8192, and the SGLang bench input field 8160.
"""

import hashlib
import json
from pathlib import Path

from tokenizers import Regex, Tokenizer, decoders, normalizers, pre_tokenizers
from tokenizers.models import BPE
from transformers import AutoTokenizer, Qwen2Tokenizer


# Published Qwen3.5 pattern, including combining marks. Qwen2Tokenizer's constant omits \p{M}.
FILE_PRETOKENIZE_REGEX = (
    r"(?i:'s|'t|'re|'ve|'m|'ll|'d)|"
    r"[^\r\n\p{L}\p{N}]?[\p{L}\p{M}]+|\p{N}| ?"
    r"[^\s\p{L}\p{M}\p{N}]+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+"
)
MARK_SAMPLE = "แง่"
REPO_ROOT = Path(__file__).resolve().parents[2]


def _regex(backend):
    state = json.loads(backend.to_str())
    return state["pre_tokenizer"]["pretokenizers"][0]["pattern"]["Regex"]


def _file_rule_directory(path: Path) -> None:
    alphabet = list(pre_tokenizers.ByteLevel.alphabet())
    vocab = {token: index for index, token in enumerate(alphabet)}
    bare = Tokenizer(BPE(
        vocab=vocab, merges=[], unk_token=None, continuing_subword_prefix="",
        end_of_word_suffix="", fuse_unk=False, byte_fallback=False,
    ))
    bare.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False, use_regex=False)
    pieces = bare.encode(MARK_SAMPLE).tokens
    # Pair that is adjacent only while the combining mark stays in the letter run.
    left, right = pieces[5], pieces[6]
    vocab[left + right] = len(vocab)
    tokenizer = Tokenizer(BPE(
        vocab=vocab, merges=[(left, right)], unk_token=None, continuing_subword_prefix="",
        end_of_word_suffix="", fuse_unk=False, byte_fallback=False,
    ))
    tokenizer.normalizer = normalizers.NFC()
    tokenizer.decoder = decoders.ByteLevel()
    tokenizer.pre_tokenizer = pre_tokenizers.Sequence([
        pre_tokenizers.Split(Regex(FILE_PRETOKENIZE_REGEX), behavior="isolated", invert=False),
        pre_tokenizers.ByteLevel(add_prefix_space=False, trim_offsets=False, use_regex=False),
    ])
    tokenizer.save(str(path / "tokenizer.json"))
    (path / "config.json").write_text(json.dumps({"model_type": "qwen3_5"}))
    (path / "tokenizer_config.json").write_text(json.dumps({
        "tokenizer_class": "Qwen2Tokenizer",
        "model_max_length": 32768,
        "add_prefix_space": False,
    }))


def test_auto_tokenizer_keeps_file_pretokenize_regex(tmp_path):
    directory = tmp_path / "qwen3_5"
    directory.mkdir()
    _file_rule_directory(directory)
    tokenizer_file = directory / "tokenizer.json"
    digest = hashlib.sha256(tokenizer_file.read_bytes()).hexdigest()
    file_ids = Tokenizer.from_file(str(tokenizer_file)).encode(MARK_SAMPLE).ids
    assert r"\p{M}" in FILE_PRETOKENIZE_REGEX

    loaded = AutoTokenizer.from_pretrained(directory, local_files_only=True)
    assert type(loaded).__name__ == "Qwen3_5Tokenizer"
    assert _regex(loaded.backend_tokenizer) == FILE_PRETOKENIZE_REGEX
    assert loaded.encode(MARK_SAMPLE, add_special_tokens=False) == file_ids

    rebuilt = Qwen2Tokenizer.from_pretrained(directory, local_files_only=True)
    assert r"\p{M}" not in _regex(rebuilt.backend_tokenizer)
    assert rebuilt.encode(MARK_SAMPLE, add_special_tokens=False) != file_ids
    assert hashlib.sha256(tokenizer_file.read_bytes()).hexdigest() == digest


def test_serving_tokenizer_pin_is_exact_and_reversible():
    pin = REPO_ROOT / "deploy" / "serving" / "qwen35-tokenizer.requirements.txt"
    requirements = [
        line.strip() for line in pin.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert requirements == ["transformers==5.19.0"]
    note = (REPO_ROOT / "docs" / "serving-tokenizer-regex.md").read_text()
    for fact in ("8529", "8192", "8160", "5.12.1", "5.16.1", "5.19.0", "5.21.0", "49116"):
        assert fact in note
