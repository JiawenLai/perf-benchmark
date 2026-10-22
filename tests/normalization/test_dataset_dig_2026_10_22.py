from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pytest
import yaml

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import LoaderContext, NormalizationContext
from perf_benchmark.pipeline.contracts.normalization import TurnDraft, compact_json_text
from perf_benchmark.pipeline.preparation.datasets import SOURCE_ORDER_COLUMN, LoaderHost
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.preparation.streaming import NormalizationHost
from perf_benchmark.plugins import create_registry
from perf_benchmark.plugins.loader.hf_datasets import HFDatasetsLoader
from perf_benchmark.plugins.loader.hf_datasets import parse_settings as parse_loader_settings
from perf_benchmark.plugins.normalization.ds1000 import (
    DS1000Normalization,
    parse_settings as parse_ds1000_settings,
)
from perf_benchmark.plugins.normalization.global_mmlu import (
    GlobalMMLUNormalization,
    parse_settings as parse_global_mmlu_settings,
)
from perf_benchmark.plugins.normalization.toolace import (
    ToolACENormalization,
    parse_settings as parse_toolace_settings,
)

ROOT = Path(__file__).resolve().parents[2]
_PLUGINS = ("global_mmlu", "toolace", "ds1000")
_EXAMPLES = ("global-mmlu", "toolace", "ds1000")
_GLOBAL = {"language": "zh", "split": "test"}
_DS1000 = {"split": "test"}
_SCHEMA_TYPES = {"object", "string", "number", "integer", "array", "boolean", "null"}


def _rows(name: str) -> list[dict]:
    path = ROOT / "examples" / "data" / name
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _schema_types(value: object) -> set[str]:
    found: set[str] = set()

    def walk(node: object) -> None:
        if isinstance(node, dict):
            kind = node.get("type")
            if isinstance(kind, str):
                found.add(kind)
            for item in node.values():
                walk(item)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(value)
    return found


def test_catalog_resolves_day4_plugins() -> None:
    registry = create_registry()
    for name in _PLUGINS:
        spec = registry.resolve("normalization", name)
        assert spec.stage == "normalization"
        assert spec.name == name


def test_example_configs_bind_day4_plugins() -> None:
    registry = create_registry()
    for name in _EXAMPLES:
        config = yaml.safe_load((ROOT / "examples" / f"{name}.yaml").read_text())
        bound = registry.bind_pipeline(config["pipeline"])
        assert bound["normalization"].name in _PLUGINS


def test_global_mmlu_letter_prompt_records_answer_only() -> None:
    assert parse_global_mmlu_settings({}) == {"language": "zh", "split": "test"}
    assert parse_global_mmlu_settings({"language": "en", "split": "dev"})["language"] == "en"
    with pytest.raises(ValueError, match="language"):
        parse_global_mmlu_settings({"language": "xx"})
    with pytest.raises(ValueError, match="split"):
        parse_global_mmlu_settings({"split": "train"})
    plugin = GlobalMMLUNormalization(parse_global_mmlu_settings(_GLOBAL))
    rows = _rows("global-mmlu.jsonl")
    assert len(rows) >= 3
    for record in rows:
        draft = list(plugin.normalize_record(record, 0))[0]
        assert isinstance(draft, TurnDraft)
        assert draft.session_id == record["sample_id"]
        assert draft.turn_id == f"{record['sample_id']}:turn-1"
        assert draft.turn_order_key == 0
        assert draft.recorded_response is None
        assert "tools" not in draft.request
        assert [message["role"] for message in draft.request["messages"]] == ["user"]
        content = draft.request["messages"][0]["content"]
        assert content == (
            f"{record['question']}\n"
            f"A. {record['option_a']}\n"
            f"B. {record['option_b']}\n"
            f"C. {record['option_c']}\n"
            f"D. {record['option_d']}\n"
            "Answer with the letter only."
        )
        assert draft.reference_output_tokens.texts == (record["answer"],)
        blob = json.dumps(draft.request)
        assert "CULTURE_SENTINEL_DO_NOT_SEND" not in blob
        assert record["culture"] not in blob
        assert draft.metadata["language"] == "zh"
        assert draft.metadata["split"] == "test"
        assert draft.metadata["subject"] == record["subject"]
        assert "sample_id" not in draft.metadata


def test_global_mmlu_rejects_empty_question_missing_option_and_bad_answer() -> None:
    plugin = GlobalMMLUNormalization(parse_global_mmlu_settings(_GLOBAL))
    record = _rows("global-mmlu.jsonl")[0]
    with pytest.raises(ValueError, match="question"):
        list(plugin.normalize_record({**record, "question": ""}, 0))
    missing = dict(record)
    del missing["option_b"]
    with pytest.raises(ValueError, match="option_b"):
        list(plugin.normalize_record(missing, 1))
    with pytest.raises(ValueError, match="option_d"):
        list(plugin.normalize_record({**record, "option_d": ""}, 2))
    with pytest.raises(ValueError, match="answer"):
        list(plugin.normalize_record({**record, "answer": "E"}, 3))
    with pytest.raises(ValueError, match="answer"):
        list(plugin.normalize_record({**record, "answer": "b"}, 4))
    with pytest.raises(TypeError, match="culture"):
        list(plugin.normalize_record({**record, "culture": ["zh"]}, 5))


def test_toolace_textify_repairs_schema_and_counts_tools() -> None:
    plugin = ToolACENormalization(parse_toolace_settings({}))
    rows = _rows("toolace.jsonl")
    assert len(rows) >= 3
    saw_space = saw_tool = saw_call = saw_recorded = saw_kept_call = False
    for index, record in enumerate(rows):
        draft = list(plugin.normalize_record(record, index))[0]
        assert draft.session_id == f"toolace-{index}"
        assert draft.turn_id == f"toolace-{index}:turn-1"
        request = draft.request
        assert any(message["role"] == "user" for message in request["messages"])
        assert any(message["role"] == "tool" for message in request["messages"])
        saw_tool = True
        assert all("tool_calls" not in message for message in request["messages"])
        names = []
        for tool in request["tools"]:
            assert tool["type"] == "function"
            assert tool["function"]["parameters"]["type"] == "object"
            assert _schema_types(tool["function"]["parameters"]) <= _SCHEMA_TYPES
            names.append(tool["function"]["name"])
        if any(" " in name for name in names):
            saw_space = True
        if index == 0:
            assert "Market Trends API" in names
        if any(
            message["role"] == "assistant" and message["content"].startswith("[")
            for message in request["messages"]
        ):
            saw_call = True
        tools_json = compact_json_text(request["tools"])
        assert tools_json in draft.estimated_input_tokens.texts
        assert record["system"] not in json.dumps(request["messages"])
        if draft.recorded_response is None:
            saw_kept_call = True
            assert request["messages"][-1]["content"].startswith("[")
        else:
            saw_recorded = True
            assert draft.recorded_response["role"] == "assistant"
            assert "RECORDED_ANSWER" in draft.recorded_response["content"]
            assert draft.recorded_response["content"] not in json.dumps(request["messages"])
            assert draft.reference_output_tokens.texts == (draft.recorded_response["content"],)
    assert saw_space and saw_tool and saw_call and saw_recorded and saw_kept_call


def test_toolace_parses_array_after_prefix_and_repairs_string_properties() -> None:
    plugin = ToolACENormalization(parse_toolace_settings({}))
    record = _rows("toolace.jsonl")[0]
    schema = {
        "type": "dict",
        "properties": json.dumps({
            "score": {"type": "float"},
            "flags": {"type": "list", "items": {"type": "int"}},
            "nested": {"type": "dict", "properties": {"item": {"type": "list"}}},
        }),
    }
    functions = [{
        "name": "Market Trends API",
        "description": "trends",
        "parameters": schema,
    }]
    system = (
        "Prefix [not json]. Here is a list of functions in JSON format that you can invoke:\n"
        + json.dumps(functions)
        + '\nPut it in the format of [func1(params_name=params_value)].'
    )
    draft = list(plugin.normalize_record({**record, "system": system}, 0))[0]
    parameters = draft.request["tools"][0]["function"]["parameters"]
    assert draft.request["tools"][0]["function"]["name"] == "Market Trends API"
    assert parameters["type"] == "object"
    assert parameters["properties"]["score"]["type"] == "number"
    assert parameters["properties"]["flags"]["type"] == "array"
    assert parameters["properties"]["flags"]["items"]["type"] == "integer"
    assert parameters["properties"]["nested"]["type"] == "object"
    assert parameters["properties"]["nested"]["properties"]["item"]["type"] == "array"
    assert "dict" not in _schema_types(parameters)
    assert "float" not in _schema_types(parameters)
    assert "list" not in _schema_types(parameters)
    assert "int" not in _schema_types(parameters)


def test_toolace_rejects_missing_functions_empty_conversations_and_bad_schema() -> None:
    plugin = ToolACENormalization(parse_toolace_settings({}))
    record = _rows("toolace.jsonl")[0]
    with pytest.raises(ValueError, match="function array"):
        list(plugin.normalize_record({**record, "system": "no functions here"}, 0))
    with pytest.raises(ValueError, match="function array"):
        list(plugin.normalize_record({
            **record,
            "system": "Use [func1(params_name=params_value)] only.",
        }, 1))
    with pytest.raises(ValueError, match="conversations"):
        list(plugin.normalize_record({**record, "conversations": []}, 2))
    with pytest.raises(ValueError, match="role"):
        list(plugin.normalize_record({
            **record,
            "conversations": [{"from": "gpt", "value": "no"}],
        }, 3))
    start = record["system"].find("[")
    functions, _end = json.JSONDecoder().raw_decode(record["system"], start)
    functions[0]["parameters"] = {"type": "widget"}
    system = record["system"][:start] + json.dumps(functions)
    with pytest.raises(ValueError, match="parameter type"):
        list(plugin.normalize_record({**record, "system": system}, 4))
    with pytest.raises(ValueError, match="unknown toolace"):
        parse_toolace_settings({"tool_content": "text"})


def test_ds1000_records_reference_and_drops_code_context() -> None:
    assert parse_ds1000_settings({})["split"] == "test"
    with pytest.raises(ValueError, match="split"):
        parse_ds1000_settings({"split": "train"})
    plugin = DS1000Normalization(parse_ds1000_settings(_DS1000))
    rows = _rows("ds1000.jsonl")
    assert len(rows) >= 3
    for record in rows:
        draft = list(plugin.normalize_record(record, 0))[0]
        problem_id = record["metadata"]["problem_id"]
        assert draft.session_id == f"ds1000-{problem_id}"
        assert draft.turn_id == f"ds1000-{problem_id}:turn-1"
        assert draft.turn_order_key == 0
        assert "tools" not in draft.request
        assert draft.request["messages"] == [{"role": "user", "content": record["prompt"]}]
        assert draft.recorded_response == {"role": "assistant", "content": record["reference_code"]}
        assert draft.reference_output_tokens.texts == (record["reference_code"],)
        assert "CODE_CONTEXT_SENTINEL_DO_NOT_SEND" not in json.dumps(draft.request)
        assert "CODE_CONTEXT_SENTINEL_DO_NOT_SEND" not in json.dumps(draft.metadata)
        assert "REFERENCE_CODE_SENTINEL_DO_NOT_SEND" not in json.dumps(draft.request)
        assert draft.metadata["license"] == "cc-by-sa-4.0"
        assert draft.metadata["library"] == record["metadata"]["library"]
        assert draft.metadata["split"] == "test"


def test_ds1000_rejects_empty_prompt_and_missing_reference() -> None:
    plugin = DS1000Normalization(parse_ds1000_settings({}))
    record = _rows("ds1000.jsonl")[0]
    with pytest.raises(ValueError, match="prompt"):
        list(plugin.normalize_record({**record, "prompt": ""}, 0))
    missing = dict(record)
    del missing["reference_code"]
    with pytest.raises(ValueError, match="reference_code"):
        list(plugin.normalize_record(missing, 1))
    with pytest.raises(ValueError, match="problem_id"):
        list(plugin.normalize_record({**record, "metadata": {"library": "Pandas"}}, 2))
    with pytest.raises(TypeError, match="metadata"):
        list(plugin.normalize_record({**record, "metadata": "0"}, 3))
    with pytest.raises(TypeError, match="code_context"):
        list(plugin.normalize_record({**record, "code_context": {"tests": 1}}, 4))


class _Source:
    def __init__(self, records):
        self.records = records
        self.fingerprint = "dataset-dig-2026-10-22"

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


async def _payload(ctx, row, name="request"):
    ctx.payloads.seal()
    ref = PayloadRef(row[f"{name}_payload_offset"], row[f"{name}_payload_bytes"])
    return json.loads(bytes(ctx.payloads.view(ref)))


async def test_text_mode_rejects_toolace(run_context) -> None:
    record = _rows("toolace.jsonl")[0]
    run = Run(name="toolace-text")
    ctx = run_context("normalization", {}, run)
    plugin = ToolACENormalization(parse_toolace_settings({}))
    host = NormalizationHost(plugin, payloads=ctx.payloads, events=ctx.events)
    with pytest.raises(ValueError, match="toolace"):
        async for _batch in host.transform(
            _Source([record]),
            NormalizationContext(ctx.base_dir, ctx.cancellation, tool_content="text"),
        ):
            pass


@pytest.mark.parametrize(
    ("name", "filename", "parser", "plugin_type", "settings"),
    [
        ("global_mmlu", "global-mmlu.jsonl", parse_global_mmlu_settings, GlobalMMLUNormalization, _GLOBAL),
        ("toolace", "toolace.jsonl", parse_toolace_settings, ToolACENormalization, {}),
        ("ds1000", "ds1000.jsonl", parse_ds1000_settings, DS1000Normalization, _DS1000),
    ],
)
async def test_jsonl_fixture_prepares_offline(
    name,
    filename,
    parser,
    plugin_type,
    settings,
    tmp_path,
    run_context,
    monkeypatch,
    tokenizer_path,
) -> None:
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    prepared = {**settings, "tokenizer_path": str(tokenizer_path)}
    parser(prepared)
    run = Run(name=name)
    ctx = run_context("loader", {}, run)
    loader = HFDatasetsLoader(parse_loader_settings({
        "dataset": "json",
        "data_files": [str(ROOT / "examples" / "data" / filename)],
        "split": "train",
        "cache_dir": str(tmp_path / name),
        "batch_rows": 8,
    }))
    plugin = create_registry().bind("normalization", name, prepared).plugin
    assert isinstance(plugin, plugin_type)
    source = await LoaderHost(loader, events=ctx.events).open(
        LoaderContext(ctx.base_dir, ctx.cancellation)
    )
    try:
        rows = []
        host = NormalizationHost(plugin, payloads=ctx.payloads, events=ctx.events)
        async for batch in host.transform(
            source, NormalizationContext(ctx.base_dir, ctx.cancellation)
        ):
            rows.extend(batch.to_pylist())
    finally:
        await source.close()
    assert len(rows) == 3
    assert rows[0]["input_kind"] == "chat"
    assert rows[0]["context_mode"] == "snapshot"
    assert rows[0]["turn_order_key"] == 0
    payload = await _payload(ctx, rows[0])
    assert payload["messages"][0]["role"] == "user"
    if name == "global_mmlu":
        assert "tools" not in payload
        assert payload["messages"][0]["content"].endswith("Answer with the letter only.")
        assert "CULTURE_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
    elif name == "toolace":
        assert payload["tools"][0]["type"] == "function"
        assert payload["tools"][0]["function"]["parameters"]["type"] == "object"
        assert payload["tools"][0]["function"]["name"] == "Market Trends API"
        assert any(message["content"].startswith("[Market Trends API(") for message in payload["messages"])
        assert all("tool_calls" not in message for message in payload["messages"])
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert "RECORDED_ANSWER" in recorded["content"]
        assert recorded["content"] not in json.dumps(payload["messages"])
    else:
        assert "tools" not in payload
        assert "CODE_CONTEXT_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert "REFERENCE_CODE_SENTINEL_DO_NOT_SEND" in recorded["content"]
        assert "REFERENCE_CODE_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
