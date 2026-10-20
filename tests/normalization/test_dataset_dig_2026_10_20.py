from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pytest
import yaml

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import LoaderContext, NormalizationContext
from perf_benchmark.pipeline.contracts.normalization import TurnDraft
from perf_benchmark.pipeline.preparation.datasets import SOURCE_ORDER_COLUMN, LoaderHost
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.preparation.streaming import NormalizationHost
from perf_benchmark.plugins import create_registry
from perf_benchmark.plugins.loader.hf_datasets import HFDatasetsLoader
from perf_benchmark.plugins.loader.hf_datasets import parse_settings as parse_loader_settings
from perf_benchmark.plugins.normalization.bfcl import (
    BFCLNormalization,
    parse_settings as parse_bfcl_settings,
)
from perf_benchmark.plugins.normalization.instructcoder import (
    InstructCoderNormalization,
    parse_settings as parse_instructcoder_settings,
)
from perf_benchmark.plugins.normalization.livecodebench import (
    LiveCodeBenchNormalization,
    parse_settings as parse_livecodebench_settings,
)
from perf_benchmark.plugins.normalization.longbench_v2 import (
    LongbenchV2Normalization,
    parse_settings as parse_longbench_v2_settings,
)
from perf_benchmark.plugins.normalization.swebench_verified import (
    SWEBenchVerifiedNormalization,
    parse_settings as parse_swebench_settings,
)

ROOT = Path(__file__).resolve().parents[2]
_PLUGINS = (
    "bfcl",
    "swebench_verified",
    "longbench_v2",
    "livecodebench",
    "instructcoder",
)
_PARSERS = {
    BFCLNormalization: parse_bfcl_settings,
    SWEBenchVerifiedNormalization: parse_swebench_settings,
    LongbenchV2Normalization: parse_longbench_v2_settings,
    LiveCodeBenchNormalization: parse_livecodebench_settings,
    InstructCoderNormalization: parse_instructcoder_settings,
}
_LONG_SETTINGS = {"max_context_chars": 20, "truncate_chars": 8}


def test_catalog_resolves_dataset_dig_plugins() -> None:
    registry = create_registry()
    for name in _PLUGINS:
        spec = registry.resolve("normalization", name)
        assert spec.stage == "normalization"
        assert spec.name == name


def test_example_configs_bind_dataset_dig_plugins() -> None:
    registry = create_registry()
    for name in (
        "bfcl-simple",
        "swebench-verified",
        "longbench-v2",
        "livecodebench",
        "instructcoder",
    ):
        config = yaml.safe_load((ROOT / "examples" / f"{name}.yaml").read_text())
        bound = registry.bind_pipeline(config["pipeline"])
        assert bound["normalization"].name in _PLUGINS


class _Source:
    def __init__(self, records):
        self.records = records
        self.fingerprint = "dataset-dig"

    @property
    def schema(self):
        return pa.Table.from_pylist(self.records).schema.append(
            pa.field(SOURCE_ORDER_COLUMN, pa.int64())
        )

    async def close(self):
        return None

    async def batches(self):
        table = pa.Table.from_pylist(self.records)
        orders = pa.array(range(len(self.records)), type=pa.int64())
        yield table.append_column(SOURCE_ORDER_COLUMN, orders).to_batches()[0]


async def _normalize(plugin_type, records, run_context, settings):
    run = Run(name="dataset-dig")
    ctx = run_context("normalization", settings, run)
    plugin = plugin_type(_PARSERS[plugin_type](settings))
    host = NormalizationHost(plugin, payloads=ctx.payloads, events=ctx.events)
    rows = []
    async for batch in host.transform(_Source(records), NormalizationContext(ctx.base_dir, ctx.cancellation)):
        rows.extend(batch.to_pylist())
    return rows, ctx


async def _payload(ctx, row):
    ctx.payloads.seal()
    ref = PayloadRef(row["request_payload_offset"], row["request_payload_bytes"])
    return json.loads(bytes(ctx.payloads.view(ref)))


def _bfcl_record(**overrides):
    record = {
        "id": "simple_0",
        "question": [[{"role": "user", "content": "Find the area."}]],
        "function": [{
            "name": "calculate_triangle_area",
            "description": "Calculate area.",
            "parameters": {
                "type": "dict",
                "properties": {"base": {"type": "integer", "description": "Base."}},
                "required": ["base"],
            },
        }],
        "input_tokens": 11,
    }
    record.update(overrides)
    return record


def _longbench_record(**overrides):
    record = {
        "_id": "lb-1",
        "context": "abcdefghij",
        "question": "Which length?",
        "choice_A": "short",
        "choice_B": "medium",
        "choice_C": "long",
        "choice_D": "unknown",
        "answer": "A",
        "input_tokens": 9,
        "output_tokens": 1,
    }
    record.update(overrides)
    return record


async def test_bfcl_simple_row_becomes_messages_and_tools(run_context) -> None:
    rows, ctx = await _normalize(BFCLNormalization, [_bfcl_record()], run_context, {"subset": "simple"})
    metadata = json.loads(rows[0]["metadata_json"])
    assert rows[0]["session_id"] == "simple_0"
    assert rows[0]["turn_id"] == "simple_0:turn-1"
    assert rows[0]["turn_order_key"] == 0
    assert rows[0]["input_kind"] == "chat"
    assert rows[0]["context_mode"] == "snapshot"
    assert rows[0]["estimated_input_tokens"] == 11
    assert metadata["request_id"] == metadata["sample_id"] == "simple_0"
    assert metadata["subset"] == "simple"
    assert await _payload(ctx, rows[0]) == {
        "messages": [{"role": "user", "content": "Find the area."}],
        "tools": [{
            "type": "function",
            "function": {
                "name": "calculate_triangle_area",
                "description": "Calculate area.",
                "parameters": {
                    "type": "object",
                    "properties": {"base": {"type": "integer", "description": "Base."}},
                    "required": ["base"],
                },
            },
        }],
    }


async def test_bfcl_converts_nested_schemas_without_rewriting_literal_values(run_context) -> None:
    record = _bfcl_record()
    parameters = record["function"][0]["parameters"]
    parameters["properties"] = {
        "rows": {"type": "list", "items": {"type": "dict", "properties": {
            "score": {"type": "float"},
            "flags": {"type": "tuple", "items": {"type": "bool"}},
        }}},
        "lookup": {"type": "dict", "additionalProperties": {"type": "double"}},
        "options": {"type": "dict", "default": {"type": "dict"}},
        "type": {"type": "string", "enum": ["dict", "list"]},
    }
    parameters["required"] = ["rows"]
    rows, ctx = await _normalize(BFCLNormalization, [record], run_context, {"subset": "simple"})
    schema = (await _payload(ctx, rows[0]))["tools"][0]["function"]["parameters"]
    assert schema == {
        "type": "object",
        "properties": {
            "rows": {"type": "array", "items": {"type": "object", "properties": {
                "score": {"type": "number"},
                "flags": {"type": "array", "items": {"type": "boolean"}},
            }}},
            "lookup": {"type": "object", "additionalProperties": {"type": "number"}},
            "options": {"type": "object", "default": {"type": "dict"}},
            "type": {"type": "string", "enum": ["dict", "list"]},
        },
        "required": ["rows"],
    }
    assert parameters["type"] == "dict"
    assert parameters["properties"]["rows"]["type"] == "list"


@pytest.mark.parametrize("kind", ["unknown", "array"])
def test_bfcl_rejects_unsupported_or_non_object_parameter_roots(kind) -> None:
    record = _bfcl_record()
    record["function"][0]["parameters"]["type"] = kind
    plugin = BFCLNormalization(parse_bfcl_settings({"subset": "simple"}))
    with pytest.raises(ValueError, match="parameter"):
        list(plugin.normalize_record(record, 0))


def test_bfcl_live_simple_subset_accepts_matching_id() -> None:
    plugin = BFCLNormalization(parse_bfcl_settings({"subset": "live_simple"}))
    drafts = list(plugin.normalize_record(_bfcl_record(id="live_simple_0-0-0"), 0))
    assert len(drafts) == 1
    assert isinstance(drafts[0], TurnDraft)
    assert drafts[0].session_id == "live_simple_0-0-0"
    assert drafts[0].turn_id == "live_simple_0-0-0:turn-1"
    assert drafts[0].turn_order_key == 0
    assert drafts[0].metadata["subset"] == "live_simple"
    assert drafts[0].request["tools"][0]["type"] == "function"


async def test_bfcl_rejects_other_subsets_and_multi_turn(run_context) -> None:
    with pytest.raises(ValueError, match="subset"):
        parse_bfcl_settings({"subset": "multiple"})
    with pytest.raises(ValueError, match="does not match subset"):
        await _normalize(
            BFCLNormalization,
            [_bfcl_record(id="live_simple_0-0-0")],
            run_context,
            {"subset": "simple"},
        )
    with pytest.raises(ValueError, match="one turn"):
        await _normalize(
            BFCLNormalization,
            [_bfcl_record(question=[[{"role": "user", "content": "one"}], [{"role": "user", "content": "two"}]])],
            run_context,
            {"subset": "simple"},
        )


async def test_swebench_verified_uses_truncated_problem_statement(run_context) -> None:
    rows, ctx = await _normalize(
        SWEBenchVerifiedNormalization,
        [{
            "instance_id": "example__repo-1",
            "repo": "example/repo",
            "problem_statement": "abcdefghij",
            "patch": "PATCH_SENTINEL_DO_NOT_SEND",
            "test_patch": "TEST_PATCH_SENTINEL",
            "input_tokens": 4,
        }],
        run_context,
        {"max_chars": 4},
    )
    metadata = json.loads(rows[0]["metadata_json"])
    payload = await _payload(ctx, rows[0])
    assert rows[0]["session_id"] == "example__repo-1"
    assert rows[0]["turn_id"] == "example__repo-1:turn-1"
    assert rows[0]["turn_order_key"] == 0
    assert payload == {"messages": [{"role": "user", "content": "abcd"}]}
    assert metadata["truncated"] is True
    assert metadata["repo"] == "example/repo"
    assert "PATCH_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
    assert "TEST_PATCH_SENTINEL" not in json.dumps(payload)


async def test_longbench_v2_truncates_and_filters_context(run_context) -> None:
    rows, ctx = await _normalize(
        LongbenchV2Normalization,
        [
            _longbench_record(),
            _longbench_record(_id="lb-drop", context="x" * 21),
        ],
        run_context,
        _LONG_SETTINGS,
    )
    metadata = json.loads(rows[0]["metadata_json"])
    assert len(rows) == 1
    assert rows[0]["session_id"] == "lb-1"
    assert rows[0]["turn_id"] == "lb-1:turn-1"
    assert rows[0]["turn_order_key"] == 0
    assert rows[0]["reference_output_tokens"] == 1
    assert metadata["truncated"] is True
    assert metadata["original_context_chars"] == 10
    payload = await _payload(ctx, rows[0])
    assert payload["messages"][0]["content"].startswith("abcdefgh\n\nQuestion: Which length?\nA. short\n")
    assert payload["messages"][0]["content"].endswith("\nAnswer with the letter only.")


async def test_longbench_v2_rejects_bad_answer_and_limits(run_context) -> None:
    with pytest.raises(ValueError, match="truncate_chars"):
        parse_longbench_v2_settings({"max_context_chars": 4, "truncate_chars": 8})
    with pytest.raises(ValueError, match="answer"):
        await _normalize(
            LongbenchV2Normalization,
            [_longbench_record(answer="E")],
            run_context,
            _LONG_SETTINGS,
        )


def test_livecodebench_pins_version_and_limits_source_rows() -> None:
    with pytest.raises(ValueError, match="version_tag"):
        parse_livecodebench_settings({"version_tag": "release_latest", "limit": 100})
    with pytest.raises(ValueError, match="limit"):
        parse_livecodebench_settings({"version_tag": "release_v6", "limit": 201})
    plugin = LiveCodeBenchNormalization(parse_livecodebench_settings({
        "version_tag": "release_v6",
        "limit": 100,
    }))
    record = {
        "question_title": "Add",
        "question_content": "Return the sum.",
        "starter_code": "def add(a, b):\n    pass\n",
        "question_id": "fixture-1",
        "platform": "fixture",
        "difficulty": "easy",
        "private_test_cases": "PRIVATE_CASE_SENTINEL",
    }
    kept = list(plugin.normalize_record(record, 99))
    assert len(kept) == 1
    assert isinstance(kept[0], TurnDraft)
    assert kept[0].session_id == "fixture-1"
    assert kept[0].turn_id == "fixture-1:turn-1"
    assert kept[0].turn_order_key == 0
    assert kept[0].metadata["version_tag"] == "release_v6"
    assert "PRIVATE_CASE_SENTINEL" not in json.dumps(kept[0].request)
    assert "Starter code:" in kept[0].request["messages"][0]["content"]
    assert list(plugin.normalize_record(record, 100)) == []


def test_instructcoder_maps_instruction_and_limits_rows() -> None:
    with pytest.raises(ValueError, match="limit"):
        parse_instructcoder_settings({"limit": 199})
    plugin = InstructCoderNormalization(parse_instructcoder_settings({"limit": 200}))
    record = {
        "instruction": "Rename the function.",
        "input": "def plus(a, b):\n    return a + b",
        "output": "def add(a, b):\n    return a + b",
    }
    kept = list(plugin.normalize_record(record, 199))
    assert kept[0].session_id == "instructcoder-200"
    assert kept[0].turn_id == "instructcoder-200:turn-1"
    assert kept[0].turn_order_key == 0
    assert kept[0].request["messages"][0]["content"].startswith("Rename the function.\n\ndef plus")
    assert kept[0].reference_output_tokens.texts == ("def add(a, b):\n    return a + b",)
    assert list(plugin.normalize_record(record, 200)) == []


@pytest.mark.parametrize(
    ("name", "filename", "settings", "session_id"),
    [
        ("bfcl", "bfcl-simple.jsonl", {"subset": "simple"}, "simple_0"),
        ("swebench_verified", "swebench-verified.jsonl", {"max_chars": 4000}, "example__repo-1"),
        ("longbench_v2", "longbench-v2.jsonl", {"max_context_chars": 100000, "truncate_chars": 32000}, "lb2-1"),
        ("livecodebench", "livecodebench.jsonl", {"version_tag": "release_v6", "limit": 100}, "fixture-1"),
        ("instructcoder", "instructcoder.jsonl", {"limit": 200}, "instructcoder-1"),
    ],
)
async def test_jsonl_fixture_prepares_one_turn(
    name,
    filename,
    settings,
    session_id,
    tmp_path,
    run_context,
    monkeypatch,
) -> None:
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    run = Run(name=name)
    ctx = run_context("loader", {}, run)
    loader = HFDatasetsLoader(parse_loader_settings({
        "dataset": "json",
        "data_files": [str(ROOT / "examples" / "data" / filename)],
        "split": "train",
        "cache_dir": str(tmp_path / name),
        "batch_rows": 8,
    }))
    plugin = create_registry().bind("normalization", name, settings).plugin
    source = await LoaderHost(loader, events=ctx.events).open(
        LoaderContext(ctx.base_dir, ctx.cancellation)
    )
    try:
        rows = []
        host = NormalizationHost(plugin, payloads=ctx.payloads, events=ctx.events)
        async for batch in host.transform(
            source,
            NormalizationContext(ctx.base_dir, ctx.cancellation),
        ):
            rows.extend(batch.to_pylist())
    finally:
        await source.close()
    assert len(rows) == 1
    assert rows[0]["session_id"] == session_id
    assert rows[0]["turn_id"] == f"{session_id}:turn-1"
    assert rows[0]["turn_order_key"] == 0
    assert rows[0]["input_kind"] == "chat"
    assert rows[0]["context_mode"] == "snapshot"
    payload = await _payload(ctx, rows[0])
    assert payload["messages"][0]["role"] == "user"
    assert payload["messages"][0]["content"]
    if name == "bfcl":
        assert payload["tools"][0]["function"]["name"] == "calculate_triangle_area"
    if name == "swebench_verified":
        assert "diff --git" not in payload["messages"][0]["content"]
    if name == "livecodebench":
        assert "PRIVATE_CASE_SENTINEL" not in payload["messages"][0]["content"]
