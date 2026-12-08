"""Opt-in tokenize-prompt shared prefixes keep sampled token ids exact."""

import json
import socket

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml
from tokenizers import Tokenizer
from tokenizers.decoders import WordPiece as WordPieceDecoder
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace
from transformers import PreTrainedTokenizerFast

from perf_benchmark.core.tokenization import ModelTokenizer
from perf_benchmark.corpus.common import read_yaml
from perf_benchmark.corpus.synthetic import generate_synthetic
from perf_benchmark.pipeline.contracts.loader import SOURCE_ORDER_COLUMN
from perf_benchmark.pipeline.contracts.normalization import compact_json_text
from perf_benchmark.plugins.metrics.standard.distribution_calculations import FORMULA_VERSION as LATENCY_FORMULA
from perf_benchmark.plugins.metrics.standard.goodput import FORMULA_VERSION as GOODPUT_FORMULA
from perf_benchmark.plugins.normalization.tokenize_prompt import TokenizePromptNormalization, parse_settings


@pytest.fixture
def model(tmp_path):
    path = tmp_path / "model"
    words = ["[UNK]", "<s>", "</s>", "system", "user", "assistant", "tool", "a", "b", "c", "d", "e", "f", "g", "h", "i", "j"]
    backend = Tokenizer(WordLevel({word: i for i, word in enumerate(words)}, unk_token="[UNK]"))
    backend.pre_tokenizer = Whitespace()
    backend.decoder = WordPieceDecoder(prefix="##", cleanup=False)
    tokenizer = PreTrainedTokenizerFast(
        tokenizer_object=backend, unk_token="[UNK]", bos_token="<s>", eos_token="</s>", model_max_length=4096,
    )
    tokenizer.chat_template = (
        "{% for message in messages %}{{ message['role'] }} {{ message['content'] or '' }} {% endfor %}"
        "{% if add_generation_prompt %}assistant{% endif %}"
    )
    tokenizer.save_pretrained(path)
    return {"path": str(path), "context_tokens": 4096}


@pytest.fixture
def offline(monkeypatch):
    def blocked(sock, *args, **kwargs):
        sock.close()
        raise AssertionError("offline preparation attempted network access")
    monkeypatch.setattr(socket.socket, "connect", blocked)


def _recipe(model, **changes):
    value = {
        "model": model, "mode": "tokenid", "sessions": 11, "seed": 7,
        "input": 32, "output_tokens": 4, "shared_prefix_tokens": 8, "prefix_groups": 4,
        "tokenize_prompt": True,
    }
    value.update(changes)
    return value


def _prompts(path):
    rows = pq.read_table(path / "data.parquet").to_pylist()
    return [row["prompt"] for row in rows]


def _balanced(assignment, groups):
    for start in range(len(assignment)):
        for length in range(groups, len(assignment) - start + 1):
            window = assignment[start:start + length]
            counts = [window.count(group) for group in range(groups)]
            assert max(counts) - min(counts) <= 1


def test_tokenize_prompt_keeps_shared_ids_and_balances_groups(tmp_path, model, monkeypatch):
    tokenizer = ModelTokenizer(model["path"])

    def rejected(*_args, **_kwargs):
        raise AssertionError("tokenize-prompt must not decode or re-encode")

    monkeypatch.setattr(tokenizer, "decode", rejected)
    monkeypatch.setattr(tokenizer, "decode_batch", rejected)
    monkeypatch.setattr(tokenizer, "count_chat_batch", rejected)
    directory = tmp_path / "exact"
    directory.mkdir()
    manifest = generate_synthetic(_recipe(model), tokenizer, directory)
    prompts = _prompts(directory)
    shared, groups = manifest["shared_prefix_tokens"], manifest["prefix_groups"]
    assert manifest["delivery"] == "tokenize-prompt"
    assert manifest["validation"]["exact_input_lengths"] is True
    assert manifest["tokenizer_fingerprint"] == tokenizer.fingerprint
    assert manifest["recipe_fingerprint"]
    assert shared == 8 and groups == 4
    assert len(prompts) == 11
    assert {len(prompt) for prompt in prompts} == {32}
    assignment = []
    seen = []
    for index, prompt in enumerate(prompts):
        prefix = tuple(prompt[:shared])
        if prefix not in seen:
            seen.append(prefix)
        group = seen.index(prefix)
        assignment.append(group)
        assert group == index % groups
        assert all(type(item) is int for item in prompt)
    assert assignment == [index % groups for index in range(11)]
    assert len(seen) == groups
    _balanced(assignment, groups)
    suffixes = [tuple(prompt[shared:]) for prompt in prompts]
    assert len(set(suffixes)) == len(suffixes)
    for index, prompt in enumerate(prompts):
        partner = prompts[index % groups]
        assert prompt[:shared] == partner[:shared]
        if index != index % groups:
            assert prompt[shared:] != partner[shared:]


def test_prefix_groups_do_not_change_input_length(tmp_path, model):
    tokenizer = ModelTokenizer(model["path"])
    lengths = []
    for groups in (1, 4):
        directory = tmp_path / f"groups-{groups}"
        directory.mkdir()
        manifest = generate_synthetic(_recipe(model, prefix_groups=groups, sessions=8), tokenizer, directory)
        prompts = _prompts(directory)
        assert manifest["prefix_groups"] == groups
        assert {len(prompt) for prompt in prompts} == {32}
        lengths.append([len(prompt) for prompt in prompts])
    assert lengths[0] == lengths[1] == [32] * 8


async def test_tokenize_prompt_package_normalizes_to_completion_ids(tmp_path, model, offline, monkeypatch):
    from perf_benchmark.corpus import cache, service

    monkeypatch.setattr(cache, "cache_root", lambda: tmp_path / "cache")
    config = tmp_path / "recipe.yaml"
    config.write_text(yaml.safe_dump(_recipe(model, sessions=5, prefix_groups=2)))
    destination = tmp_path / "package"
    result = await service.execute("generate", config, destination)
    assert result["cache_hit"] is False
    assert result["delivery"] == "tokenize-prompt"
    assert result["validation"]["exact_input_lengths"] is True
    binding = read_yaml(destination / "input.yaml")
    assert binding["normalization"]["plugin"] == "tokenize-prompt"
    assert binding["normalization"]["settings"] == {}
    assert not (destination / "profile").exists()
    table = pq.read_table(destination / "data.parquet")
    ordered = table.append_column(SOURCE_ORDER_COLUMN, pa.array(range(table.num_rows), type=pa.int64()))
    drafts = list(TokenizePromptNormalization(parse_settings({})).normalize_batch(ordered.to_batches()[0]))
    assert len(drafts) == 5
    stored = table.column("prompt").to_pylist()
    for draft, prompt in zip(drafts, stored, strict=True):
        assert draft.input_kind == "completion"
        assert draft.context_mode == "snapshot"
        assert draft.request == {"prompt": prompt}
        assert json.loads(compact_json_text(draft.request))["prompt"] == prompt
        assert draft.estimated_input_tokens == len(prompt)


async def test_ratio_recipe_roundtrips_through_offline_generation_and_cache(tmp_path, model, offline, monkeypatch):
    from perf_benchmark.corpus import cache, service

    monkeypatch.setattr(cache, "cache_root", lambda: tmp_path / "cache")
    recipe = _recipe(model, sessions=5, prefix_groups=2)
    recipe.pop("shared_prefix_tokens")
    recipe["shared_prefix_ratio"] = "25%"
    config = tmp_path / "ratio.yaml"
    config.write_text(yaml.safe_dump(recipe))
    destination = tmp_path / "package"
    first = await service.execute("generate", config, destination)
    assert first["cache_hit"] is False
    assert first["shared_prefix_tokens"] == 8
    assert first["requested_shared_prefix_ratio"] == 0.25
    assert first["validation"]["exact_input_lengths"] is True
    assert {len(prompt) for prompt in _prompts(destination)} == {32}
    second = await service.execute("generate", config, tmp_path / "cached")
    assert second["cache_hit"] is True
    assert (destination / "data.parquet").read_bytes() == (tmp_path / "cached/data.parquet").read_bytes()
    config.write_text(yaml.safe_dump({**recipe, "shared_prefix_tokens": 8}))
    with pytest.raises(ValueError, match="only one of"):
        await service.execute("generate", config, tmp_path / "conflicting")
    assert not (tmp_path / "conflicting").exists()


def test_legacy_tokenid_stays_text_when_tokenize_prompt_is_unset(tmp_path, model):
    tokenizer = ModelTokenizer(model["path"])
    recipe = _recipe(model, sessions=3, prefix_groups=1)
    recipe.pop("tokenize_prompt")
    plain = tmp_path / "plain"
    explicit = tmp_path / "false"
    plain.mkdir()
    explicit.mkdir()
    manifest = generate_synthetic(recipe, tokenizer, plain)
    generate_synthetic({**recipe, "tokenize_prompt": False}, tokenizer, explicit)
    assert manifest["validation"]["exact_input_lengths"] is False
    assert "delivery" not in manifest
    assert (plain / "data.parquet").read_bytes() == (explicit / "data.parquet").read_bytes()
    rows = pq.read_table(plain / "data.parquet").to_pylist()
    assert all(isinstance(json.loads(row["messages"]), list) for row in rows)
    assert "prompt" not in rows[0]


@pytest.mark.parametrize("changes", [
    {"multi_turn": True},
    {"turns": [{"input_tokens": 8}]},
    {"mode": "string"},
    {"tokenize_prompt": "yes"},
])
def test_tokenize_prompt_rejects_multi_turn_and_non_tokenid(model, changes):
    recipe = _recipe(model)
    recipe.update(changes)
    with pytest.raises(ValueError, match="tokenize-prompt|tokenize_prompt|single-turn|mode tokenid|boolean"):
        generate_synthetic(recipe, None, None)


def test_normalization_rejects_multi_turn_settings_and_rows():
    with pytest.raises(ValueError, match="single-turn"):
        parse_settings({"multi_turn": True})
    assert parse_settings({"multi_turn": False}) == {}
    plugin = TokenizePromptNormalization(parse_settings({}))
    with pytest.raises(ValueError, match="single-turn"):
        list(plugin.normalize_record({
            "id": "session", "prompt": [1, 2], "requested_output_tokens": 1, "turns": [[1], [2]],
        }, 0))


def test_examples_wire_tokenize_prompt_through_completions():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    recipe = read_yaml(root / "examples/corpus/tokenid-tokenize-prompt.yaml")
    legacy = read_yaml(root / "examples/corpus/tokenid.yaml")
    run = read_yaml(root / "examples/corpus/run-tokenize-prompt.yaml")
    assert recipe["mode"] == "tokenid" and recipe["tokenize_prompt"] is True
    assert recipe["prefix_groups"] >= 1 and "tokenize_prompt" not in legacy
    pipeline = run["pipeline"]
    assert pipeline["normalization"]["plugin"] == "tokenize-prompt"
    assert pipeline["executor"]["plugin"] == "openai-completions"
    assert pipeline["executor"]["settings"]["cache_isolation"] == "none"
    assert pipeline["executor"]["settings"]["base_url"].rstrip("/").endswith(":8000")


def test_latency_and_goodput_formula_versions_stay_pinned():
    assert LATENCY_FORMULA == "standard-window-v15"
    assert GOODPUT_FORMULA == "serving-goodput-v2"
