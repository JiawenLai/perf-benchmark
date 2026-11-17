from typing import Any
import asyncio
from copy import deepcopy
import json
import socket
import threading

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from tokenizers import Tokenizer
from tokenizers.decoders import WordPiece as WordPieceDecoder
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace
from transformers import PreTrainedTokenizerFast
import yaml

from perf_benchmark.corpus.common import publish_directory, read_yaml
from perf_benchmark.corpus.compare import compare_profiles, validate_service_lengths
from perf_benchmark.corpus.service import execute, prepared_source
from perf_benchmark.corpus.source import analyze_source
from perf_benchmark.core.tokenization import ModelTokenizer
from perf_benchmark.corpus.requests import fit_input, request_token_ids, validate_request
from perf_benchmark.plugins.selector.all import AllSelector


@pytest.mark.parametrize("spec", [
    {"method": "uniform", "min": 4, "max": 12},
    {"method": "gaussian", "min": 4, "max": 12, "mean": 8, "variance": 16},
    {"method": "zipf", "min": 4, "max": 12, "alpha": 1.5},
])
def test_synthetic_distributions_match_aisbench_formulas(spec):
    import numpy as np
    from perf_benchmark.corpus.synthetic import length_sampler

    sample = length_sampler(spec, np.random.default_rng(91))
    reference = np.random.default_rng(91)
    expected = []
    for _ in range(100):
        if spec["method"] == "uniform":
            value = reference.uniform(4, 12)
        elif spec["method"] == "gaussian":
            value = reference.normal(8, 4)
        else:
            value = reference.zipf(1.5)
        expected.append(int(np.clip(value, 4, 12)))
    assert [sample() for _ in range(100)] == expected


@pytest.mark.parametrize("mode,input_spec", [
    ("string", 100), ("tokenid", 100),
    ("string", {"method": "uniform", "min": 50, "max": 100}),
    ("string", {"method": "gaussian", "min": 50, "max": 100, "mean": 75, "variance": 100}),
    ("string", {"method": "zipf", "min": 50, "max": 100, "alpha": 1.5}),
])
async def test_synthetic_modes_roundtrip_and_cache(tmp_path, model, offline, monkeypatch, mode, input_spec):
    from perf_benchmark.corpus import cache, service

    monkeypatch.setattr(cache, "cache_root", lambda: tmp_path / "cache")
    value = {"model": model, "mode": mode, "sessions": 8, "seed": 42, "input": input_spec,
             "output_tokens": {"method": "uniform", "min": 8, "max": 16}}
    if mode == "tokenid":
        value["shared_prefix_tokens"] = 90
    output = await produce(tmp_path, value, mode)
    tokenizer = ModelTokenizer(model["path"], base_dir=tmp_path)
    rows = decoded_rows(output)
    assert len(rows) == 8
    assert all(len(request_token_ids(tokenizer, row)) == row["input_tokens"] for row in rows)
    assert all(8 <= row["requested_output_tokens"] < 16 for row in rows)
    texts = [row["messages"][0]["content"] for row in rows]
    if mode == "string":
        if isinstance(input_spec, int):
            assert set(texts) == {" ".join(["A"] * input_spec)}
        else:
            assert all(set(text.split()) == {"A"} and 50 <= len(text.split()) <= 100 for text in texts)
    else:
        import random
        prefix = tokenizer.decode(random.Random(42).choices(tokenizer.ordinary, k=90))
        assert all(text.startswith(prefix) for text in texts)
        assert len(set(texts)) == 8
    manifest = read_yaml(output / "manifest.yaml")
    assert manifest["validation"]["exact_input_lengths"] is False

    def unexpected(*args):
        raise AssertionError("synthetic corpus was regenerated")

    monkeypatch.setattr(service, "generate", unexpected)
    result = await service.execute("generate", tmp_path / (mode + ".yaml"), tmp_path / "copy")
    assert result["cache_hit"] is True
    assert (output / "data.parquet").read_bytes() == (tmp_path / "copy" / "data.parquet").read_bytes()


def test_sequential_prefix_plan_matches_cold_start_formula():
    from perf_benchmark.corpus.synthetic import sequential_prefix_plan

    explicit = sequential_prefix_plan(100, 512, 1, shared_prefix_tokens=256)
    assert explicit["requested_target_hit_rate"] is None
    assert explicit["theoretical_prefix_hit_tokens"] == 99 * 256
    assert explicit["theoretical_prefix_query_tokens"] == 100 * 512
    assert explicit["theoretical_prefix_hit_rate"] == (99 * 256) / (100 * 512)

    chosen = sequential_prefix_plan(100, 512, 1, target_hit_rate=0.6)
    assert chosen["shared_prefix_tokens"] == 310
    assert chosen["theoretical_prefix_hit_rate"] == (99 * 310) / (100 * 512)
    grouped = sequential_prefix_plan(100, 512, 5, target_hit_rate=0.6)
    assert grouped["shared_prefix_tokens"] == round(0.6 * 100 * 512 / 95)
    assert grouped["prefix_groups"] == 5
    assert sequential_prefix_plan(4, 100, 1, target_hit_rate=0.75)["shared_prefix_tokens"] == 100
    assert sequential_prefix_plan(4, 100, 4, target_hit_rate=0)["shared_prefix_tokens"] == 0
    assert set(explicit) == {
        "shared_prefix_tokens", "prefix_groups", "requested_target_hit_rate",
        "theoretical_prefix_hit_tokens", "theoretical_prefix_query_tokens",
        "theoretical_prefix_hit_rate",
    }


def test_block_grid_and_dp_lanes_reverse_calculate_prefix_len():
    from perf_benchmark.corpus.synthetic import _warm_lanes, sequential_prefix_plan

    for sessions in range(1, 25):
        for groups in range(1, sessions + 1):
            assert _warm_lanes(sessions, groups, 1) == sessions - groups
    plain = sequential_prefix_plan(100, 512, 1, target_hit_rate=0.6)
    unit = sequential_prefix_plan(100, 512, 1, target_hit_rate=0.6, block_size=1, dp_size=1)
    assert unit["shared_prefix_tokens"] == plain["shared_prefix_tokens"] == 310
    assert unit["theoretical_prefix_hit_rate"] == plain["theoretical_prefix_hit_rate"]
    assert unit["effective_target_hit_rate"] == unit["theoretical_prefix_hit_rate"]
    assert unit["block_size"] == 1 and unit["dp_size"] == 1

    aligned = sequential_prefix_plan(100, 512, 1, target_hit_rate=0.6, block_size=16)
    assert aligned["shared_prefix_tokens"] == 304
    assert aligned["theoretical_prefix_hit_tokens"] == 99 * 304
    assert aligned["effective_target_hit_rate"] == aligned["theoretical_prefix_hit_rate"]
    assert aligned["theoretical_prefix_hit_rate"] == (99 * 304) / (100 * 512)
    assert aligned["reachable_prefix_hit_rate_min"] == 0.0
    assert aligned["reachable_prefix_hit_rate_max"] == 99 / 100
    assert aligned["dp_size"] == 1
    # 40/96 lands on 2.5 blocks; round-half-even selects 2 blocks.
    tie = sequential_prefix_plan(2, 48, 1, target_hit_rate=40 / 96, block_size=16)
    assert tie["shared_prefix_tokens"] == 32
    low = sequential_prefix_plan(2, 48, 1, target_hit_rate=8 / 96, block_size=16)
    assert low["shared_prefix_tokens"] == 0

    ranked = sequential_prefix_plan(100, 512, 1, target_hit_rate=0.6, block_size=16, dp_size=2)
    assert ranked["shared_prefix_tokens"] == 320
    assert ranked["theoretical_prefix_hit_tokens"] == 98 * 320
    assert ranked["dp_size"] == 2
    explicit = sequential_prefix_plan(4, 16, 1, shared_prefix_tokens=8, block_size=8, dp_size=2)
    assert explicit["theoretical_prefix_hit_tokens"] == 2 * 8
    assert explicit["effective_target_hit_rate"] is None
    assert explicit["block_size"] == 8
    uneven = sequential_prefix_plan(7, 32, 3, shared_prefix_tokens=16, block_size=16, dp_size=2)
    assert uneven["theoretical_prefix_hit_tokens"] == 16
    unaligned = sequential_prefix_plan(4, 100, 1, target_hit_rate=0.74)
    assert unaligned["shared_prefix_tokens"] == 99


@pytest.mark.parametrize("kwargs", [
    {"groups": 0}, {"groups": 3, "sessions": 2}, {"groups": True},
    {"shared_prefix_tokens": 10, "target_hit_rate": 0.1},
    {"shared_prefix_tokens": -1}, {"shared_prefix_tokens": 101},
    {"target_hit_rate": 1.1}, {"target_hit_rate": -0.01}, {"target_hit_rate": True},
    {"target_hit_rate": 0.9, "sessions": 2, "groups": 1},
    {"block_size": 0}, {"block_size": True}, {"dp_size": 0}, {"dp_size": True},
    {"shared_prefix_tokens": 10, "block_size": 16},
    {"target_hit_rate": 0.74, "sessions": 4, "size": 100, "block_size": 16},
])
def test_sequential_prefix_plan_rejects_invalid_controls(kwargs):
    from perf_benchmark.corpus.synthetic import sequential_prefix_plan

    kwargs = dict(kwargs)
    sessions = kwargs.pop("sessions", 4)
    size = kwargs.pop("size", 100)
    groups = kwargs.pop("groups", 1)
    with pytest.raises(ValueError):
        sequential_prefix_plan(sessions, size, groups, **kwargs)


@pytest.mark.parametrize("prefix", [0, 100])
async def test_synthetic_prefix_boundaries(tmp_path, model, offline, prefix):
    value = {"model": model, "mode": "tokenid", "sessions": 3, "seed": 1,
             "input": 100, "output_tokens": 8, "shared_prefix_tokens": prefix}
    output = await produce(tmp_path, value, "boundary")
    texts = [row["messages"][0]["content"] for row in decoded_rows(output)]
    assert len(set(texts)) == (1 if prefix == 100 else 3)


@pytest.mark.parametrize("changes", [
    {"shared_prefix_tokens": -1}, {"shared_prefix_tokens": 101},
    {"target_prefix_hit_rate": 1.1}, {"target_prefix_hit_rate": True},
    {"prefix_groups": 0}, {"prefix_groups": 2},
    {"shared_prefix_tokens": 10, "target_prefix_hit_rate": 0.2},
    {"target_prefix_hit_rate": 0.5},
    {"block_size": 0}, {"block_size": True}, {"dp_size": 0}, {"dp_size": True},
    {"shared_prefix_tokens": 10, "block_size": 16},
    {"input": 0}, {"input": True}, {"input": {"method": "uniform", "min": 1, "max": 2}},
    {"output_tokens": {"method": "gaussian", "min": 1, "max": 10, "mean": 5, "variance": -1}},
    {"output_tokens": {"method": "zipf", "min": 1, "max": 10, "alpha": 1}},
    {"output_tokens": {"method": "uniform", "min": 10, "max": 1}},
    {"output_tokens": {"method": "uniform", "min": 1, "max": 10, "extra": 2}},
    {"lengths": []}, {"model": {"context_tokens": 1}},
])
def test_synthetic_rejects_invalid_configuration(tmp_path, model, changes):
    from perf_benchmark.corpus.generation import generate

    value = {"model": model, "mode": "tokenid", "sessions": 1, "input": 100, "output_tokens": 8, **changes}
    with pytest.raises(ValueError):
        generate(value, ModelTokenizer(model["path"]), tmp_path)


@pytest.fixture
def model(tmp_path):
    path = tmp_path / "model"
    words = ["[UNK]", "<s>", "</s>", "system", "user", "assistant", "tool", "a", "b", "c", "d", "e", "f", "g", "h", "i", "j"]
    backend = Tokenizer(WordLevel({word: i for i, word in enumerate(words)}, unk_token="[UNK]"))
    backend.pre_tokenizer = Whitespace()
    backend.decoder = WordPieceDecoder(prefix="##", cleanup=False)
    tokenizer = PreTrainedTokenizerFast(tokenizer_object=backend, unk_token="[UNK]", bos_token="<s>", eos_token="</s>", model_max_length=4096)
    tokenizer.chat_template = "{% if tools %}{{ tools | tojson }} {% endif %}{% for message in messages %}{{ message['role'] }} {{ message['content'] or '' }} {% if message.get('tool_calls') %}{{ message['tool_calls'] | tojson }} {% endif %}{% endfor %}{% if add_generation_prompt %}assistant{% endif %}"
    tokenizer.save_pretrained(path)
    return {"path": str(path), "context_tokens": 4096}


@pytest.fixture
def offline(monkeypatch):
    def blocked(sock, *args, **kwargs):
        sock.close()
        raise AssertionError("offline preparation attempted network access")
    monkeypatch.setattr(socket.socket, "connect", blocked)


def recipe(model, **changes):
    return {
        "model": model, "mode": "random", "sessions": 4, "seed": 12,
        "lengths": [{"weight": 1, "turns": [{"input_tokens": 48, "output_tokens": 8}, {"input_tokens": 80, "output_tokens": 12}]}],
        "scenarios": [{"name": "coding", "system": ["a b", "c d"], "user": [{"prefix": "a ", "suffix": " b"}, {"prefix": "c "}]}],
        **changes,
    }


async def produce(tmp_path, value, name):
    config = tmp_path / (name + ".yaml")
    config.write_text(yaml.safe_dump(value))
    destination = tmp_path / name
    await execute("generate", config, destination)
    return destination


def decoded_rows(path):
    rows = pq.read_table(path / "data.parquet").to_pylist()
    for row in rows:
        for key in ("messages", "tools", "tool_choice", "chat_template_kwargs"):
            if isinstance(row[key], str):
                row[key] = json.loads(row[key])
    return rows


async def test_random_exact_reproducible_roundtrip_and_all_selector(tmp_path, model, offline):
    value = recipe(model)
    first = await produce(tmp_path, value, "first")
    second = await produce(tmp_path, value, "second")
    assert (first / "data.parquet").read_bytes() == (second / "data.parquet").read_bytes()
    tokenizer = ModelTokenizer(model["path"], base_dir=tmp_path)
    rows = decoded_rows(first)
    assert len(rows) == 8
    assert {row["input_tokens"] for row in rows} == {48, 80}
    assert all(len(request_token_ids(tokenizer, row)) == row["input_tokens"] for row in rows)
    assert all("usage" not in row and "output_tokens" not in row for row in rows)
    seen = []
    await analyze_source(prepared_source(first), tmp_path, lambda sessions: seen.extend(
        [(identifier, [(turn.requested_output_tokens, turn.reference_output_tokens, request) for turn, request in turns]) for identifier, turns in sessions]
    ))
    assert len(seen) == 4
    assert all([item[:2] for item in turns] == [(8, None), (12, None)] for _, turns in seen)
    assert read_yaml(first / "profile" / "profile.yaml")["turns"] == 8
    assert read_yaml(first / "manifest.yaml")["validation"]["service_output_lengths"] == "not_run"
    # Independently exercise the new selector on normalized mock batches.
    from perf_benchmark.pipeline.preparation.streaming import NORMALIZED_SCHEMA
    records = []
    for source_order, (session, turn) in enumerate((("b", 2), ("a", 1), ("b", 1))):
        records.append({"source_order": source_order, "session_id": session, "turn_id": str(source_order),
                        "turn_order_key": turn, "input_kind": "chat", "context_mode": "snapshot",
                        "request_payload_offset": 0, "request_payload_bytes": 2, "estimated_input_tokens": 1,
                        "metadata_json": "{}"})
    table = pa.Table.from_pylist(records, schema=NORMALIZED_SCHEMA)
    result = AllSelector({}).select(table)
    selected = table.take(result.indices).to_pylist()
    assert [(row["session_id"], row["turn_order_key"]) for row in selected] == [("b", 1), ("b", 2), ("a", 1)]


async def test_generate_reuses_cache_and_rebuilds_when_recipe_changes(tmp_path, model, offline, monkeypatch):
    from perf_benchmark.corpus import cache, service

    monkeypatch.setattr(cache, "cache_root", lambda: tmp_path / "cache")
    value = recipe(model)
    first = await produce(tmp_path, value, "first")
    original = (first / "data.parquet").read_bytes()
    generator = service.generate

    def unexpected(*args):
        raise AssertionError("unchanged corpus was regenerated")

    monkeypatch.setattr(service, "generate", unexpected)
    await produce(tmp_path, value, "second")
    config = tmp_path / "first.yaml"
    hit = await service.execute("generate", config, first)
    assert hit["cache_hit"] is True
    assert (first / "data.parquet").read_bytes() == original
    assert (tmp_path / "second" / "data.parquet").read_bytes() == original

    monkeypatch.setattr(service, "generate", generator)
    changed = recipe(model, seed=13)
    config.write_text(yaml.safe_dump(changed))
    miss = await service.execute("generate", config, first)
    assert miss["cache_hit"] is False
    assert (first / "data.parquet").read_bytes() != original
    assert len([path for path in (tmp_path / "cache").iterdir() if path.is_dir()]) == 2
    current_key = read_yaml(first / ".generation-cache.yaml")["key"]
    (tmp_path / "cache" / current_key / "data.parquet").write_bytes(b"broken")
    rebuilt = await service.execute("generate", config, first)
    assert rebuilt["cache_hit"] is False
    assert (tmp_path / "cache" / current_key / "data.parquet").read_bytes() == (first / "data.parquet").read_bytes()


async def test_seed_generation_cache_tracks_source_changes(tmp_path, model, offline, monkeypatch):
    from perf_benchmark.corpus import cache, service

    monkeypatch.setattr(cache, "cache_root", lambda: tmp_path / "cache")
    source = await produce(tmp_path, recipe(model), "source")
    config = tmp_path / "seed.yaml"
    config.write_text(yaml.safe_dump(recipe(model, mode="seed", source=prepared_source(source))))
    output = tmp_path / "seed"
    await service.execute("generate", config, output)
    before = (output / ".generation-cache.yaml").read_bytes()
    parquet = source / "data.parquet"
    import os
    stat = parquet.stat()
    os.utime(parquet, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    await service.execute("generate", config, output)
    assert (output / ".generation-cache.yaml").read_bytes() != before


async def test_profile_cache_repairs_missing_file_and_tracks_profile_change(tmp_path, model, offline, monkeypatch):
    from perf_benchmark.corpus import cache, service

    monkeypatch.setattr(cache, "cache_root", lambda: tmp_path / "cache")
    source = await produce(tmp_path, recipe(model), "source")
    config = tmp_path / "profile.yaml"
    config.write_text(yaml.safe_dump({"model": model, "mode": "profile", "profile": str(source / "profile"),
                                      "sessions": 2, "seed": 42}))
    output = tmp_path / "profile-result"
    await service.execute("generate", config, output)
    before = (output / ".generation-cache.yaml").read_bytes()
    (output / "data.parquet").unlink()
    await service.execute("generate", config, output)
    assert (output / "data.parquet").is_file()
    assert (output / ".generation-cache.yaml").read_bytes() == before
    source_manifest = source / "profile" / "profile.yaml"
    import os
    stat = source_manifest.stat()
    os.utime(source_manifest, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    await service.execute("generate", config, output)
    assert (output / ".generation-cache.yaml").read_bytes() != before


async def test_offline_source_preserves_sessions_across_metadata_batches(tmp_path, model, offline):
    dataset = await produce(tmp_path, recipe(model, sessions=65), "many-sessions")
    observed = []
    await analyze_source(prepared_source(dataset), tmp_path, lambda sessions: observed.extend(
        (identity, [turn.ordinal for turn, _ in turns]) for identity, turns in sessions
    ))
    assert len(observed) == 65
    assert [ordinals for _, ordinals in observed] == [[0, 1]] * 65


async def test_offline_source_spills_metadata_without_changing_sessions(tmp_path, model, offline, monkeypatch):
    from perf_benchmark.corpus import source as corpus_source

    dataset = await produce(tmp_path, recipe(model), "spilled-source")
    monkeypatch.setattr(corpus_source, "_METADATA_MEMORY_BYTES", 1)
    observed = []
    await analyze_source(prepared_source(dataset), tmp_path, lambda sessions: observed.extend(
        (identity, [turn.ordinal for turn, _ in turns]) for identity, turns in sessions
    ))
    assert len(observed) == 4
    assert [ordinals for _, ordinals in observed] == [[0, 1]] * 4


async def test_unknown_corpus_command_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="unknown dataset command"):
        await execute("unknown", tmp_path / "missing.yaml", tmp_path / "output")


async def test_baseline_seed_and_profile_preserve_joint_structure(tmp_path, model, offline):
    source = await produce(tmp_path, recipe(model), "source")
    config = tmp_path / "baseline.yaml"
    config.write_text(yaml.safe_dump({"model": model, "source": prepared_source(source), "baseline": {"output_policy": "fixed"}}))
    await execute("stats", config, tmp_path / "with-baseline")
    original, baseline = decoded_rows(source), decoded_rows(tmp_path / "with-baseline" / "baseline")
    assert [row["messages"] for row in baseline] == [row["messages"] for row in original]
    assert [row["input_tokens"] for row in baseline] == [row["input_tokens"] for row in original]
    assert all(row["output_tokens"] is None for row in baseline)
    seed_recipe = recipe(model, mode="seed", source=prepared_source(source))
    seed = await produce(tmp_path, seed_recipe, "seed")
    seed_again = await produce(tmp_path, seed_recipe, "seed-again")
    assert (seed / "data.parquet").read_bytes() == (seed_again / "data.parquet").read_bytes()
    profile_recipe = {"model": model, "mode": "profile", "sessions": 5, "seed": 71, "profile": str(source / "profile")}
    profile = await produce(tmp_path, profile_recipe, "profile")
    again = await produce(tmp_path, profile_recipe, "profile-again")
    assert (profile / "data.parquet").read_bytes() == (again / "data.parquet").read_bytes()
    rows = decoded_rows(profile)
    assert [(row["input_tokens"], row["requested_output_tokens"]) for row in rows] == [(48, 8), (80, 12)] * 5
    assert rows[0]["messages"] != decoded_rows(source)[0]["messages"]
    result = compare_profiles(source / "profile", profile / "profile")
    assert result["total_variation"]["session_joint_lengths"] == 0
    assert result["total_variation"]["unigram"] > 0
    assert compare_profiles(profile / "profile", profile / "profile")["total_variation"]["bigram"] == 0
    # The earlier fitted user message must be identical when replayed in history.
    for first, second in zip(rows[::2], rows[1::2], strict=True):
        assert first["messages"] == second["messages"][:len(first["messages"])]


def tools_history():
    return {
        "tools": [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object", "properties": {"key": {"type": "string"}}}}}],
        "history": [
            {"role": "user", "content": "a b"},
            {"role": "assistant", "content": None, "tool_calls": [{"id": "call-1", "type": "function", "function": {"name": "lookup", "arguments": '{"key":"a"}'}}]},
            {"role": "tool", "tool_call_id": "call-1", "content": "b c"},
        ],
    }


async def test_tools_and_fixed_prompts_counted_and_not_truncated(tmp_path, model, offline):
    scene = {"name": "tools", "system": ["a", "b"], "user": [{"prefix": "c "}], **tools_history()}
    value = recipe(model, scenarios=[scene], lengths=[{"turns": [{"input_tokens": 240, "output_tokens": 8}]}])
    destination = await produce(tmp_path, value, "tools")
    row = decoded_rows(destination)[0]
    tokenizer = ModelTokenizer(model["path"], base_dir=tmp_path)
    assert len(request_token_ids(tokenizer, row)) == 240
    assert row["messages"][1:4] == scene["history"]
    assert row["tools"] == scene["tools"]
    with pytest.raises(ValueError, match="fixed"):
        await produce(tmp_path, recipe(model, scenarios=[scene], lengths=[{"turns": [{"input_tokens": 8, "output_tokens": 8}]}]), "too-small")
    assert not (tmp_path / "too-small").exists()


@pytest.mark.parametrize("mutation", ["duplicate", "missing", "arguments", "multimodal", "order"])
def test_invalid_tool_chains(mutation):
    scene = tools_history()
    request: dict[str, Any] = {"tools": scene["tools"], "messages": scene["history"] + [{"role": "user", "content": "a"}]}
    if mutation == "duplicate":
        request["messages"].insert(3, deepcopy(request["messages"][2]))
    elif mutation == "missing":
        request["messages"].pop(2)
    elif mutation == "arguments":
        request["messages"][1]["tool_calls"][0]["function"]["arguments"] = "broken"
    elif mutation == "multimodal":
        request["messages"][0]["content"] = [{"type": "image_url", "image_url": "private"}]
    else:
        request["messages"].insert(0, {"role": "assistant", "content": "a"})
    with pytest.raises(ValueError):
        validate_request(request)


def test_exact_repair_reencodes_and_is_bounded(tmp_path, model, monkeypatch):
    tokenizer = ModelTokenizer(model["path"], base_dir=tmp_path)
    request = {"messages": [{"role": "user", "content": ""}]}
    calls = []
    monkeypatch.setattr(tokenizer, "decode", lambda tokens: " ".join("a b" for _ in tokens))
    fit_input(tokenizer, request, 0, "", "", 10, 2, lambda n: [7] * n, context_tokens=4096)
    assert len(request_token_ids(tokenizer, request)) == 10
    monkeypatch.setattr(tokenizer, "decode", lambda tokens: calls.append(len(tokens)) or "")
    with pytest.raises(ValueError, match="32 correction"):
        fit_input(tokenizer, request, 0, "", "", 10, 2, lambda n: [7] * n, context_tokens=4096)
    # The initial empty body has already been counted before the correction loop.
    assert len(calls) == 31
    assert all(calls)
    with pytest.raises(ValueError, match="context"):
        fit_input(tokenizer, request, 0, "", "", 4090, 10, lambda n: [], context_tokens=4096)


def test_atomic_publish_existing_and_failed_cleanup(tmp_path):
    destination = tmp_path / "artifact"
    with pytest.raises(RuntimeError):
        with publish_directory(destination) as root:
            (root / "partial").write_text("private")
            raise RuntimeError()
    assert not destination.exists()
    assert not list(tmp_path.glob(".dataset-*"))
    destination.mkdir()
    with pytest.raises(FileExistsError):
        with publish_directory(destination):
            pass


def test_usage_validation_never_infers_missing_values():
    record = {"status": "succeeded", "estimated_input_tokens": 12, "requested_output_tokens": 8,
              "metadata": {"dataset_output_policy": "fixed"}, "usage": {"prompt_tokens": 12, "completion_tokens": 8},
              "measurements": {"request": {"finish_reason": "length"}}}
    assert validate_service_lengths([record])["status"] == "passed"
    for missing in ({}, {"prompt_tokens": 12}, {"prompt_tokens": 12, "completion_tokens": 7}):
        assert validate_service_lengths([{**record, "usage": missing}])["status"] == "not_passed"
    assert validate_service_lengths([{**record, "measurements": {}}])["status"] == "not_passed"
    assert validate_service_lengths([])["status"] == "not_passed"


def benchmark_config(dataset, database, endpoint, model_name="mock"):
    return {"name": "offline-workload-e2e", "logging": {"level": "WARNING"}, "pipeline": {
        **prepared_source(dataset), "selector": {"plugin": "all"},
        "executor": {"plugin": "openai-chat", "settings": {"base_url": endpoint, "model": model_name}},
        "scheduler": {"plugin": "session-closed-loop", "settings": {
            "max_active_sessions": 2, "max_concurrency": 2,
            "stop": {"session_count": 4}, "on_exhausted": "error",
        }},
        "metrics": {"plugin": "standard"}, "saver": {"plugin": "sqlite", "settings": {"path": str(database)}},
        "exporter": {},
    }}


@pytest.mark.parametrize("mode", ["random", "string", "tokenid"])
async def test_generated_data_enters_existing_pipeline_and_sqlite(tmp_path, model, capsys, mode):
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from perf_benchmark.pipeline.coordinator import Coordinator
    from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader

    value = recipe(model) if mode == "random" else {
        "model": model, "mode": mode, "sessions": 8, "input": 48, "output_tokens": 8,
        **({"shared_prefix_tokens": 24} if mode == "tokenid" else {}),
    }
    dataset = await produce(tmp_path, value, "http-input")
    tokenizer = ModelTokenizer(model["path"], base_dir=tmp_path)
    requests = []

    async def complete(incoming):
        request = await incoming.json()
        requests.append(request)
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(incoming)
        await response.write(b'data: {"choices":[{"delta":{"content":"private-generated-output"}}]}\n\n')
        await response.write(("data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "length"}], "usage": {
            "prompt_tokens": len(request_token_ids(tokenizer, request)), "completion_tokens": request["max_tokens"],
        }}) + "\n\ndata: [DONE]\n\n").encode())
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    database = tmp_path / "result.db"
    async with TestServer(app) as server:
        config = benchmark_config(dataset, database, str(server.make_url("")))
        config["pipeline"]["scheduler"]["settings"]["stop"]["session_count"] = value["sessions"]
        run = await Coordinator().execute(config, base_dir=tmp_path)
    assert run.status == "succeeded"
    reader = SQLiteResultReader(database)
    records = tuple(reader.iter_turn_records(run.id))
    assert len(records) == 8
    assert validate_service_lengths(records)["status"] == "passed"
    assert all(row["reference_output_tokens"] is None for row in records)
    assert all(request["ignore_eos"] is True for request in requests)
    assert "private-generated-output" not in database.read_bytes().decode(errors="ignore")
    assert "private-generated-output" not in capsys.readouterr().out


async def test_cancellation_joins_thread_before_removing_artifact(tmp_path, model, monkeypatch):
    from perf_benchmark.corpus import service

    started, release, completed = threading.Event(), threading.Event(), threading.Event()
    original = service.generate
    def paused(*args):
        started.set()
        assert release.wait(5)
        try:
            return original(*args)
        finally:
            completed.set()
    monkeypatch.setattr(service, "generate", paused)
    task = asyncio.create_task(produce(tmp_path, recipe(model), "cancelled"))
    assert await asyncio.to_thread(started.wait, 5)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert completed.is_set()
    assert not (tmp_path / "cancelled").exists()
    assert not list(tmp_path.glob(".dataset-*"))


async def test_stats_rejects_remote_live_and_missing_output_targets(tmp_path, model, offline):
    from perf_benchmark.corpus.source import validate_source

    source = prepared_source(tmp_path)
    source["loader"]["settings"]["data_files"] = "https://invalid.invalid/private.parquet"
    with pytest.raises(ValueError, match="local"):
        validate_source(source, tmp_path)
    source = prepared_source(tmp_path)
    source["normalization"]["settings"]["live_continuation"] = True
    with pytest.raises(ValueError, match="live history"):
        validate_source(source, tmp_path)
    raw = tmp_path / "raw.parquet"
    pq.write_table(pa.Table.from_pylist([{"id": "one", "token_name": "one", "created": "2000-01-01T00:00:00Z", "messages": [{"role": "user", "content": "a b c d e f"}]}]), raw)
    source = prepared_source(tmp_path)
    source["loader"]["settings"]["data_files"] = str(raw)
    config = tmp_path / "stats.yaml"
    config.write_text(yaml.safe_dump({"model": model, "source": source}))
    await execute("stats", config, tmp_path / "stats")
    value = {"model": model, "mode": "profile", "profile": str(tmp_path / "stats"), "sessions": 1, "seed": 3}
    with pytest.raises(ValueError, match="output_tokens"):
        await produce(tmp_path, value, "missing-output")
    await produce(tmp_path, {**value, "output_tokens": 2}, "explicit-output")


def test_performance_comparison_requires_observed_conditions_and_repetition(tmp_path, monkeypatch):
    from perf_benchmark.corpus import compare as comparison

    observations = {}
    class Reader:
        def __init__(self, path):
            self.index = int(path.stem)
        def run_ids(self):
            return ("run",)
        def summary(self, run_id):
            return {"status": "succeeded"}
        def iter_turn_records(self, run_id):
            return [{"status": "succeeded", "estimated_input_tokens": 12, "requested_output_tokens": 8,
                     "metadata": {"dataset_output_policy": "fixed", "dataset_tokenizer_fingerprint": "model", "execution_fingerprint": observations.get("execution", "same")},
                     "usage": {"prompt_tokens": 12, "completion_tokens": 8}, "measurements": {"request": {"finish_reason": "length"}}}]
        def trials(self, run_id):
            return [{"trial_id": f"trial-{self.index}-{ordinal}", "parameters": {"max_concurrency": observations.get("max_concurrency", 2)}, "metadata": {"scheduler_plugin": "turn-closed-loop", "scheduler_fingerprint": "same"}}
                    for ordinal in range(observations.get("trial_count", 1))]
        def metric_points(self, run_id, *, scope, scope_id, window):
            assert observations.get("trial_count", 1) == 1, "must not choose an arbitrary trial"
            if (run_id, scope, scope_id, window) != ("run", "trial", f"trial-{self.index}-0", "overall") or observations.get("missing_metrics"):
                return {}
            return {name: {"unit": "unit", "formula_version": "v1", "statistics": {statistic: value}, "statistic_metadata": {statistic: {"availability": observations.get("availability", "available")}}}
                    for name, statistic, value in (("ttft", "am", 10), ("tpot", "am", 3), ("e2e", "am", 40), ("workload_rps", "value", 20), ("success_rate", "value", 1))}
    monkeypatch.setattr(comparison, "SQLiteResultReader", Reader)
    conditions = {"deployment": "fixed", "scheduler": "turn-closed-loop", "max_concurrency": 2, "output_policy": "fixed", "cache_state": "verified-disabled"}
    runs = [{"side": side, "sqlite": f"{index}.db", "conditions": conditions, "conditions_verified": True}
            for index, side in enumerate(("real", "generated", "generated", "real", "real", "generated"))]
    result = comparison.compare_performance(runs, tmp_path)
    assert result["status"] == "reported_without_pass_threshold"
    assert all(metric["availability"] == "available" for metric in result["metrics"].values())
    assert result["runs"][0]["metrics"] == {"ttft": 10, "tpot": 3, "e2e": 40, "workload_rps": 20, "failure_rate": 0}
    assert result["metrics"]["ttft"]["relative_delta"] == 0
    assert comparison.compare_performance(runs, tmp_path, {"ttft": 0.05})["status"] == "passed_user_thresholds"
    for missing in ({"missing_metrics": True}, {"availability": "unavailable"}):
        observations.update(missing)
        result = comparison.compare_performance(runs, tmp_path, {"ttft": 0.05})
        assert result["status"] == "not_passed_user_thresholds"
        assert all(metric["availability"] == "unavailable" for metric in result["metrics"].values())
        assert result["runs"][0]["metrics"] == dict.fromkeys(("ttft", "tpot", "e2e", "workload_rps", "failure_rate"))
        observations.clear()
    for trial_count in (0, 2):
        observations["trial_count"] = trial_count
        result = comparison.compare_performance(runs, tmp_path)
        assert result["status"] == "not_comparable"
        assert "compare requires one trial per run, not a mixed max_concurrency sweep" in result["reasons"]
        assert all(metric["availability"] == "unavailable" for metric in result["metrics"].values())
    observations.clear()
    observations["max_concurrency"] = 3
    assert comparison.compare_performance(runs, tmp_path)["status"] == "not_comparable"
    observations.clear()
    runs[0]["conditions_verified"] = False
    assert comparison.compare_performance(runs, tmp_path)["status"] == "not_comparable"
    assert comparison.compare_performance(runs[:2], tmp_path)["status"] == "not_comparable"


async def test_generation_default_seed_matches_zero_and_changes_content(tmp_path, model, offline):
    value = recipe(model)
    del value["seed"]
    default = await produce(tmp_path, value, "default")
    zero = await produce(tmp_path, {**value, "seed": 0}, "zero")
    other = await produce(tmp_path, {**value, "seed": 1}, "other")
    assert (default / "data.parquet").read_bytes() == (zero / "data.parquet").read_bytes()
    assert decoded_rows(default) != decoded_rows(other)


def test_target_hit_rate_and_prefix_groups_share_decoded_prefixes(tmp_path, model):
    import random
    from perf_benchmark.corpus.common import fingerprint
    from perf_benchmark.corpus.synthetic import generate_synthetic, sequential_prefix_plan

    tokenizer = ModelTokenizer(model["path"])
    value = {"model": model, "mode": "tokenid", "sessions": 6, "seed": 7,
             "input": 20, "output_tokens": 4, "target_prefix_hit_rate": 0.4, "prefix_groups": 2}
    plan = sequential_prefix_plan(6, 20, 2, target_hit_rate=0.4)
    generate_synthetic(value, tokenizer, tmp_path)
    rows = decoded_rows(tmp_path)
    rng = random.Random(7)
    prefixes = [tokenizer.decode(rng.choices(tokenizer.ordinary, k=plan["shared_prefix_tokens"]))]
    prefixes.append(tokenizer.decode(random.Random(fingerprint([7, "prefix-group", 1])).choices(
        tokenizer.ordinary, k=plan["shared_prefix_tokens"])))
    assert len(rows) == 6
    assert all(row["messages"][0]["content"].startswith(prefixes[index % 2]) for index, row in enumerate(rows))
    assert len({row["messages"][0]["content"] for row in rows}) == 6
    manifest = read_yaml(tmp_path / "manifest.yaml")
    assert manifest["shared_prefix_tokens"] == plan["shared_prefix_tokens"]
    assert manifest["prefix_groups"] == 2
    assert manifest["requested_target_hit_rate"] == 0.4
    assert manifest["theoretical_prefix_hit_rate"] == plan["theoretical_prefix_hit_rate"]
    assert manifest["validation"]["exact_input_lengths"] is False


def test_single_prefix_group_keeps_the_request_rng(tmp_path, model):
    from perf_benchmark.corpus.synthetic import generate_synthetic

    tokenizer = ModelTokenizer(model["path"])
    base = {"model": model, "mode": "tokenid", "sessions": 4, "seed": 3,
            "input": 16, "output_tokens": 4, "shared_prefix_tokens": 6}
    plain, grouped = tmp_path / "plain", tmp_path / "grouped"
    plain.mkdir()
    grouped.mkdir()
    generate_synthetic(base, tokenizer, plain)
    generate_synthetic({**base, "prefix_groups": 1}, tokenizer, grouped)
    assert decoded_rows(plain) == decoded_rows(grouped)
    manifest = read_yaml(plain / "manifest.yaml")
    assert manifest["requested_target_hit_rate"] is None
    assert manifest["theoretical_prefix_hit_tokens"] == 3 * 6
    assert manifest["theoretical_prefix_query_tokens"] == 4 * 16


@pytest.mark.parametrize("tokenize_prompt", [False, True])
@pytest.mark.parametrize("ratio,size,prefix,normalized", [
    (0.9, 100, 90, 0.9), ("90%", 100, 90, 0.9), (" 90% ", 33, 29, 0.9),
    (0.29, 100, 29, 0.29), ("29%", 100, 29, 0.29),
    (0, 32, 0, 0), ("0%", 32, 0, 0), (1, 32, 32, 1), ("100%", 32, 32, 1),
])
def test_shared_prefix_ratio_preserves_equivalent_token_payloads(
    tmp_path, model, tokenize_prompt, ratio, size, prefix, normalized,
):
    from perf_benchmark.corpus.synthetic import generate_synthetic

    tokenizer = ModelTokenizer(model["path"])
    recipe = {"model": model, "mode": "tokenid", "sessions": 6, "seed": 7,
              "input": size, "output_tokens": 4, "prefix_groups": 3, "tokenize_prompt": tokenize_prompt}
    explicit, proportional = tmp_path / "explicit", tmp_path / "proportional"
    explicit.mkdir()
    proportional.mkdir()
    expected = generate_synthetic({**recipe, "shared_prefix_tokens": prefix}, tokenizer, explicit)
    actual = generate_synthetic({**recipe, "shared_prefix_ratio": ratio}, tokenizer, proportional)
    assert (explicit / "data.parquet").read_bytes() == (proportional / "data.parquet").read_bytes()
    assert actual["shared_prefix_tokens"] == prefix
    assert actual["requested_shared_prefix_ratio"] == normalized
    assert actual["requested_target_hit_rate"] is None
    assert actual["theoretical_prefix_hit_rate"] == expected["theoretical_prefix_hit_rate"]
    assert "requested_shared_prefix_ratio" not in expected
    assert read_yaml(proportional / "manifest.yaml") == actual
    if tokenize_prompt:
        assert {len(row["prompt"]) for row in pq.read_table(proportional / "data.parquet").to_pylist()} == {size}


@pytest.mark.parametrize("controls", [
    {"shared_prefix_ratio": 0.9, "shared_prefix_tokens": 90},
    {"shared_prefix_ratio": 0, "shared_prefix_tokens": 0},
    {"shared_prefix_ratio": "90%", "shared_prefix_tokens": None},
    {"shared_prefix_ratio": 0.9, "target_prefix_hit_rate": 0.5},
    {"shared_prefix_ratio": 0, "shared_prefix_tokens": 0, "target_prefix_hit_rate": 0},
])
def test_shared_prefix_ratio_rejects_conflicting_controls_before_writing(tmp_path, model, controls):
    from perf_benchmark.corpus.synthetic import generate_synthetic

    recipe = {"model": model, "mode": "tokenid", "sessions": 6, "input": 100, "output_tokens": 4, **controls}
    with pytest.raises(ValueError, match="only one of.*shared_prefix_tokens.*shared_prefix_ratio.*target_prefix_hit_rate"):
        generate_synthetic(recipe, ModelTokenizer(model["path"]), tmp_path)
    assert not (tmp_path / "data.parquet").exists()
    assert not (tmp_path / "manifest.yaml").exists()


@pytest.mark.parametrize("ratio", [
    True, False, None, -0.01, 1.01, float("nan"), float("inf"),
    "90", "0.9", "-1%", "101%", "NaN%", "Infinity%", "%", "90%%", [], {},
])
def test_shared_prefix_ratio_rejects_invalid_values(tmp_path, model, ratio):
    from perf_benchmark.corpus.synthetic import generate_synthetic

    recipe = {"model": model, "mode": "tokenid", "sessions": 6, "input": 100,
              "output_tokens": 4, "shared_prefix_ratio": ratio}
    with pytest.raises(ValueError, match="shared_prefix_ratio must"):
        generate_synthetic(recipe, ModelTokenizer(model["path"]), tmp_path)
    assert not (tmp_path / "data.parquet").exists()


def test_shared_prefix_ratio_keeps_explicit_block_alignment_rules(tmp_path, model):
    from perf_benchmark.corpus.synthetic import generate_synthetic

    recipe = {"model": model, "mode": "tokenid", "sessions": 6, "input": 32, "prefix_groups": 2,
              "output_tokens": 4, "block_size": 16, "dp_size": 2, "shared_prefix_ratio": "50%"}
    result = generate_synthetic(recipe, ModelTokenizer(model["path"]), tmp_path)
    assert result["shared_prefix_tokens"] == 16 and result["requested_shared_prefix_ratio"] == 0.5
    assert result["effective_target_hit_rate"] is None
    with pytest.raises(ValueError, match="multiple of block_size"):
        generate_synthetic({**recipe, "shared_prefix_ratio": "90%"}, ModelTokenizer(model["path"]), tmp_path)


def test_full_shared_prefix_repeats_once_per_group(tmp_path, model):
    from perf_benchmark.corpus.synthetic import generate_synthetic

    generate_synthetic({
        "model": model, "mode": "tokenid", "sessions": 4, "seed": 1,
        "input": 8, "output_tokens": 2, "shared_prefix_tokens": 8, "prefix_groups": 2,
    }, ModelTokenizer(model["path"]), tmp_path)
    texts = [row["messages"][0]["content"] for row in decoded_rows(tmp_path)]
    assert texts[0] == texts[2] and texts[1] == texts[3] and texts[0] != texts[1]
    manifest = read_yaml(tmp_path / "manifest.yaml")
    assert manifest["theoretical_prefix_hit_tokens"] == 2 * 8
    assert manifest["theoretical_prefix_query_tokens"] == 4 * 8


def test_prefix_examples_use_the_sequential_plan():
    from pathlib import Path
    from perf_benchmark.corpus.synthetic import sequential_prefix_plan
    from perf_benchmark.plugins.scheduler.turn_closed_loop import validate

    root = Path(__file__).resolve().parents[2]
    recipe = read_yaml(root / "examples/corpus/prefix-hit-rate.yaml")
    plan = sequential_prefix_plan(
        recipe["sessions"], recipe["input"], recipe["prefix_groups"],
        target_hit_rate=recipe["target_prefix_hit_rate"],
    )
    assert "shared_prefix_tokens" not in recipe
    assert plan["shared_prefix_tokens"] == 310
    assert plan["theoretical_prefix_hit_rate"] == (99 * 310) / (100 * 512)
    blocks = read_yaml(root / "examples/corpus/prefix-hit-rate-blocks.yaml")
    block_plan = sequential_prefix_plan(
        blocks["sessions"], blocks["input"], blocks["prefix_groups"],
        target_hit_rate=blocks["target_prefix_hit_rate"],
        block_size=blocks["block_size"], dp_size=blocks["dp_size"],
    )
    assert block_plan["shared_prefix_tokens"] == 304
    assert block_plan["shared_prefix_tokens"] % blocks["block_size"] == 0
    assert block_plan["theoretical_prefix_hit_rate"] == (99 * 304) / (100 * 512)
    tokenid = read_yaml(root / "examples/corpus/tokenid.yaml")
    assert tokenid["shared_prefix_tokens"] == 1024
    assert "target_prefix_hit_rate" not in tokenid
    run = read_yaml(root / "examples/corpus/run-prefix.yaml")
    assert run["pipeline"]["scheduler"]["settings"]["stop"]["session_count"] == recipe["sessions"]
    assert run["pipeline"]["scheduler"]["settings"]["max_concurrency"] == 1
    assert run["pipeline"]["scheduler"]["settings"]["on_exhausted"] == "error"
    assert run["pipeline"]["executor"]["settings"]["cache_isolation"] == "none"
    validate(run["pipeline"]["scheduler"]["settings"])


@pytest.mark.parametrize("extra", [
    {"target_prefix_hit_rate": 0.5}, {"shared_prefix_ratio": 0.5}, {"block_size": 16}, {"dp_size": 2},
])
def test_string_mode_rejects_prefix_controls(tmp_path, model, extra):
    from perf_benchmark.corpus.generation import generate

    value = {"model": model, "mode": "string", "sessions": 1, "input": 4, "output_tokens": 2, **extra}
    with pytest.raises(ValueError):
        generate(value, ModelTokenizer(model["path"]), tmp_path)


def test_random_mode_rejects_block_size(tmp_path, model):
    from perf_benchmark.corpus.generation import generate

    with pytest.raises(ValueError):
        generate({**recipe(model), "block_size": 16}, ModelTokenizer(model["path"]), tmp_path)


def test_block_aligned_generation_records_the_solved_prefix(tmp_path, model):
    import random
    from perf_benchmark.corpus.synthetic import generate_synthetic

    tokenizer = ModelTokenizer(model["path"])
    value = {"model": model, "mode": "tokenid", "sessions": 4, "seed": 7, "input": 16,
             "output_tokens": 2, "target_prefix_hit_rate": 0.3, "block_size": 8, "dp_size": 2}
    generate_synthetic(value, tokenizer, tmp_path)
    rows = decoded_rows(tmp_path)
    manifest = read_yaml(tmp_path / "manifest.yaml")
    # Two cold ranks leave two warm requests. 0.3 solves to one block of 8, not 16.
    assert manifest["shared_prefix_tokens"] == 8
    assert manifest["block_size"] == 8
    assert manifest["dp_size"] == 2
    assert manifest["requested_target_hit_rate"] == 0.3
    assert manifest["effective_target_hit_rate"] == manifest["theoretical_prefix_hit_rate"]
    assert manifest["theoretical_prefix_hit_rate"] == (2 * 8) / (4 * 16)
    assert manifest["reachable_prefix_hit_rate_max"] == (2 * 16) / (4 * 16)
    shared = tokenizer.decode(random.Random(7).choices(tokenizer.ordinary, k=8))
    texts = [row["messages"][0]["content"] for row in rows]
    assert all(text.startswith(shared) for text in texts)
    assert len(set(texts)) == 4


@pytest.mark.parametrize("mode,prefix", [("string", 0), ("tokenid", 0), ("tokenid", 24), ("tokenid", 48)])
def test_batched_synthesis_matches_serial_sampling(tmp_path, model, monkeypatch, mode, prefix):
    import random
    import numpy as np
    from perf_benchmark.corpus import synthetic
    from perf_benchmark.corpus.common import fingerprint

    tokenizer = ModelTokenizer(model["path"])
    value = {"model": model, "mode": mode, "sessions": 17, "seed": -42,
             "input": 48, "output_tokens": {"method": "uniform", "min": 8, "max": 16}}
    if mode == "tokenid":
        value["shared_prefix_tokens"] = prefix
    rng = random.Random(-42)
    shared = tokenizer.decode(rng.choices(tokenizer.ordinary, k=prefix)) if mode == "tokenid" else ""
    lengths = np.random.default_rng(int(fingerprint([-42, "lengths"]), 16))
    expected = []
    for _ in range(17):
        output = int(lengths.uniform(8, 16))
        text = " ".join(["A"] * 48) if mode == "string" else shared + tokenizer.decode(rng.choices(tokenizer.ordinary, k=48-prefix))
        expected.append((text, output, len(request_token_ids(tokenizer, {"messages": [{"role": "user", "content": text}]}))))
    for batch_rows, batch_tokens in ((1, 1), (5, 100), (128, 65536)):
        monkeypatch.setattr(synthetic, "_BATCH_ROWS", batch_rows)
        monkeypatch.setattr(synthetic, "_BATCH_TOKENS", batch_tokens)
        path = tmp_path / f"batch-{batch_rows}"
        path.mkdir()
        synthetic.generate_synthetic(value, tokenizer, path)
        actual = [(row["messages"][0]["content"], row["requested_output_tokens"], row["input_tokens"]) for row in decoded_rows(path)]
        assert actual == expected


def test_string_counts_reused_across_batches(tmp_path, model, monkeypatch):
    from perf_benchmark.corpus import synthetic
    tokenizer = ModelTokenizer(model["path"])
    original = tokenizer.count_chat_batch
    calls = []
    def count(conversations):
        calls.append(len(conversations))
        return original(conversations)
    monkeypatch.setattr(tokenizer, "count_chat_batch", count)
    monkeypatch.setattr(synthetic, "_BATCH_ROWS", 2)
    synthetic.generate_synthetic({"model": model, "mode": "string", "sessions": 9,
                                  "input": 48, "output_tokens": 8}, tokenizer, tmp_path)
    assert calls == [1]


def test_shared_prefix_decoded_once_per_group(tmp_path, model, monkeypatch):
    import random
    from perf_benchmark.corpus.common import fingerprint
    from perf_benchmark.corpus.generation import generate
    tokenizer = ModelTokenizer(model["path"])
    expected = [tuple(random.Random(fingerprint([12, "coding", group])).choices(tokenizer.ordinary, k=12)) for group in range(2)]
    counts = dict.fromkeys(expected, 0)
    original = tokenizer.decode
    def decode(ids):
        key = tuple(ids)
        if key in counts:
            counts[key] += 1
        return original(ids)
    monkeypatch.setattr(tokenizer, "decode", decode)
    generate(recipe(model, sessions=8, lengths=[{"turns": [{"input_tokens": 48, "output_tokens": 8}]}],
                    scenarios=[{"name": "coding", "shared_prefix_tokens": 12, "prefix_groups": 2}]), tokenizer, tmp_path)
    assert list(counts.values()) == [1, 1]
    rows = decoded_rows(tmp_path)
    for i, row in enumerate(rows):
        assert row["messages"][0]["content"].startswith(original(expected[i % 2]) + "\n")
        assert len(request_token_ids(tokenizer, row)) == 48


def test_comparison_does_not_retain_per_request_fingerprints(tmp_path, monkeypatch):
    import weakref
    from perf_benchmark.corpus import compare as comparison
    class Identity(str):
        pass
    live = weakref.WeakSet()
    peak = 0
    class Reader:
        def __init__(self, path):
            self.name = path.stem
        def run_ids(self):
            return ('run',)
        def summary(self, run_id):
            return {'status': 'succeeded'}
        def iter_turn_records(self, run_id):
            nonlocal peak
            for i in range(200):
                identity = Identity(f'{self.name}-{i}')
                live.add(identity)
                peak = max(peak, len(live))
                yield {'metadata': {'execution_fingerprint': identity,
                       'dataset_tokenizer_fingerprint': 'same', 'dataset_output_policy': 'natural'}}
        def trials(self, run_id):
            return []
        def metric_points(self, *args, **kwargs):
            return {}
    monkeypatch.setattr(comparison, 'SQLiteResultReader', Reader)
    runs = [{'side': side, 'sqlite': f'{i}.db', 'conditions': {'output_policy': 'natural'}}
            for i, side in enumerate(('real', 'generated', 'generated', 'real', 'real', 'generated'))]
    result = comparison.compare_performance(runs, tmp_path)
    assert result['status'] == 'not_comparable'
    assert 'recorded execution or scheduler settings differ' in result['reasons']
    assert peak < 20
