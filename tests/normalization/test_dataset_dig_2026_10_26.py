from __future__ import annotations

import json
from datetime import datetime, timezone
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
from perf_benchmark.plugins.normalization.belebele import (
    BelebeleNormalization,
    parse_settings as parse_belebele_settings,
)
from perf_benchmark.plugins.normalization.belebele import _LANGUAGES
from perf_benchmark.plugins.normalization.hermes_fc import (
    HermesFCNormalization,
    parse_settings as parse_hermes_settings,
)
from perf_benchmark.plugins.normalization.numinamath_cot import (
    NuminaMathCoTNormalization,
    parse_settings as parse_numina_settings,
)

ROOT = Path(__file__).resolve().parents[2]
_PLUGINS = ("numinamath_cot", "hermes_fc", "belebele")
_EXAMPLES = ("numinamath-cot", "hermes-fc", "belebele")
_NUMINA = {"split": "test"}
_HERMES = {"config": "func_calling_singleturn"}
_BELEBELE = {"language": "zho_Hans", "split": "test"}
_LETTERS = ("A", "B", "C", "D")
_SCHEMA_TYPES = {"object", "string", "number", "integer", "array", "boolean", "null"}
_SUFFIX = "\nPlease reason step by step, and put your final answer within \\boxed{}."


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


def test_catalog_resolves_day5_plugins() -> None:
    registry = create_registry()
    names = registry.names("normalization")
    assert len(names) == 43
    for name in _PLUGINS:
        spec = registry.resolve("normalization", name)
        assert spec.stage == "normalization"
        assert spec.name == name
        assert name in names


def test_example_configs_bind_day5_plugins() -> None:
    registry = create_registry()
    for name in _EXAMPLES:
        config = yaml.safe_load((ROOT / "examples" / f"{name}.yaml").read_text())
        bound = registry.bind_pipeline(config["pipeline"])
        assert bound["normalization"].name in _PLUGINS


def test_numinamath_cot_records_solution_and_ignores_messages() -> None:
    assert parse_numina_settings({}) == {"split": "test", "max_rows": None}
    assert parse_numina_settings({"split": "train", "max_rows": 2, "source": "aops_forum"}) == {
        "split": "train",
        "max_rows": 2,
        "source": "aops_forum",
    }
    with pytest.raises(ValueError, match="split"):
        parse_numina_settings({"split": "validation"})
    with pytest.raises(ValueError, match="max_rows"):
        parse_numina_settings({"split": "train"})
    with pytest.raises(ValueError, match="max_rows"):
        parse_numina_settings({"split": "train", "max_rows": 0})
    with pytest.raises(ValueError, match="source"):
        parse_numina_settings({"source": ""})
    with pytest.raises(ValueError, match="source"):
        parse_numina_settings({"source": 1})
    with pytest.raises(ValueError, match="unknown numinamath_cot"):
        parse_numina_settings({"messages": True})
    plugin = NuminaMathCoTNormalization(parse_numina_settings(_NUMINA))
    rows = _rows("numinamath-cot.jsonl")
    assert len(rows) >= 3
    for index, record in enumerate(rows):
        draft = list(plugin.normalize_record(record, index))[0]
        assert isinstance(draft, TurnDraft)
        assert draft.session_id == f"numinamath_cot/test/{index}"
        assert draft.turn_id == f"numinamath_cot/test/{index}:turn-1"
        assert draft.turn_order_key == 0
        assert "tools" not in draft.request
        assert draft.request["messages"] == [{
            "role": "user",
            "content": f"{record['problem']}{_SUFFIX}",
        }]
        assert draft.recorded_response == {"role": "assistant", "content": record["solution"]}
        assert draft.reference_output_tokens.texts == (record["solution"],)
        blob = json.dumps(draft.request)
        assert "SOLUTION_SENTINEL_DO_NOT_SEND" not in blob
        assert "MESSAGES_SENTINEL_DO_NOT_SEND" not in blob
        assert "MESSAGES_SENTINEL_DO_NOT_SEND" not in json.dumps(draft.metadata)
        assert draft.metadata["license"] == "apache-2.0"
        assert draft.metadata["split"] == "test"
        assert draft.metadata["source"] == record["source"]
        assert "messages" not in draft.metadata


def test_numinamath_cot_caps_train_and_filters_source() -> None:
    plugin = NuminaMathCoTNormalization(parse_numina_settings({
        "split": "train",
        "max_rows": 1,
        "source": "synthetic_math",
    }))
    rows = _rows("numinamath-cot.jsonl")
    assert list(plugin.normalize_record(rows[0], 0)) == []
    assert list(plugin.normalize_record(rows[1], 1)) == []
    matched = NuminaMathCoTNormalization(parse_numina_settings({
        "split": "test",
        "source": "cn_k12",
    }))
    kept = list(matched.normalize_record(rows[2], 4))
    assert len(kept) == 1
    assert kept[0].session_id == "numinamath_cot/test/4"
    assert kept[0].metadata["source"] == "cn_k12"
    assert list(matched.normalize_record(rows[0], 5)) == []


def test_numinamath_cot_rejects_empty_problem_and_non_text_solution() -> None:
    plugin = NuminaMathCoTNormalization(parse_numina_settings({}))
    record = _rows("numinamath-cot.jsonl")[0]
    with pytest.raises(ValueError, match="problem"):
        list(plugin.normalize_record({**record, "problem": ""}, 0))
    missing = dict(record)
    del missing["solution"]
    with pytest.raises(ValueError, match="solution"):
        list(plugin.normalize_record(missing, 1))
    with pytest.raises(ValueError, match="solution"):
        list(plugin.normalize_record({**record, "solution": 1}, 2))
    with pytest.raises(ValueError, match="source"):
        list(plugin.normalize_record({**record, "source": ["aops_forum"]}, 3))


def test_hermes_fc_textify_strips_system_tools_and_repairs_schema() -> None:
    assert parse_hermes_settings({}) == {"config": "func_calling_singleturn"}
    with pytest.raises(ValueError, match="config"):
        parse_hermes_settings({"config": "glaive_func_calling"})
    with pytest.raises(ValueError, match="unknown hermes_fc"):
        parse_hermes_settings({"tool_calls": True})
    plugin = HermesFCNormalization(parse_hermes_settings(_HERMES))
    rows = _rows("hermes-fc.jsonl")
    assert len(rows) >= 3
    saw_call = saw_recorded = saw_kept_system = saw_repaired = False
    for index, record in enumerate(rows):
        draft = list(plugin.normalize_record(record, index))[0]
        assert draft.session_id == record["id"]
        assert draft.turn_id == f"{record['id']}:turn-1"
        request = draft.request
        assert any(message["role"] == "user" for message in request["messages"])
        assert all("tool_calls" not in message for message in request["messages"])
        assert any(
            message["role"] == "assistant" and "<tool_call>" in message["content"]
            for message in request["messages"]
        )
        saw_call = True
        blob = json.dumps(request["messages"])
        assert "TOOLS_XML_SENTINEL" not in blob
        tools_json = compact_json_text(request["tools"])
        assert tools_json in draft.estimated_input_tokens.texts
        assert "TOOLS_XML_SENTINEL" not in tools_json
        for tool in request["tools"]:
            assert tool["type"] == "function"
            assert tool["function"]["parameters"]["type"] == "object"
            assert _schema_types(tool["function"]["parameters"]) <= _SCHEMA_TYPES
        if any(message["role"] == "system" and "INSTRUCTION_SENTINEL" in message["content"]
               for message in request["messages"]):
            saw_kept_system = True
            assert "<tools>" not in json.dumps(request["messages"])
        if index == 1:
            saw_repaired = True
            parameters = request["tools"][0]["function"]["parameters"]
            assert parameters["properties"]["score"]["type"] == "number"
            assert parameters["properties"]["flags"]["type"] == "array"
            assert parameters["properties"]["flags"]["items"]["type"] == "integer"
            assert parameters["properties"]["nested"]["type"] == "object"
            assert "dict" not in _schema_types(parameters)
            assert "float" not in _schema_types(parameters)
            assert "list" not in _schema_types(parameters)
            assert "int" not in _schema_types(parameters)
        if draft.recorded_response is None:
            assert request["messages"][-1]["content"].lstrip().startswith("<tool_call>")
        else:
            saw_recorded = True
            assert draft.recorded_response["role"] == "assistant"
            assert "RECORDED_ANSWER" in draft.recorded_response["content"]
            assert "<tool_call>" not in draft.recorded_response["content"]
            assert draft.recorded_response["content"] not in blob
            assert draft.reference_output_tokens.texts == (draft.recorded_response["content"],)
        assert draft.metadata["license"] == "apache-2.0"
        assert draft.metadata["config"] == "func_calling_singleturn"
        assert draft.metadata["category"] == record["category"]
    assert saw_call and saw_recorded and saw_kept_system and saw_repaired
    dropped = list(plugin.normalize_record(rows[2], 2))[0]
    roles = [message["role"] for message in dropped.request["messages"]]
    assert roles.count("system") == 1
    assert "INSTRUCTION_ONLY_SENTINEL" in dropped.request["messages"][0]["content"]
    assert "<tools>" not in dropped.request["messages"][0]["content"]


def test_hermes_fc_rejects_bad_tools_conversations_and_schema() -> None:
    plugin = HermesFCNormalization(parse_hermes_settings({}))
    record = _rows("hermes-fc.jsonl")[0]
    with pytest.raises(ValueError, match="JSON list"):
        list(plugin.normalize_record({**record, "tools": "not-json"}, 0))
    with pytest.raises(ValueError, match="tools"):
        list(plugin.normalize_record({**record, "tools": "[]"}, 1))
    with pytest.raises(TypeError, match="tools"):
        list(plugin.normalize_record({**record, "tools": None}, 2))
    with pytest.raises(ValueError, match="conversations"):
        list(plugin.normalize_record({**record, "conversations": []}, 3))
    with pytest.raises(ValueError, match="role"):
        list(plugin.normalize_record({
            **record,
            "conversations": [{"from": "user", "value": "no"}],
        }, 4))
    with pytest.raises(ValueError, match="user turn"):
        list(plugin.normalize_record({
            **record,
            "conversations": [
                {"from": "system", "value": "only tools stay out"},
                {"from": "gpt", "value": "<tool_call>{}</tool_call>"},
            ],
        }, 5))
    with pytest.raises(ValueError, match="not closed"):
        broken = dict(record)
        broken["conversations"] = [
            {"from": "system", "value": "before <tools> no close"},
            *record["conversations"][1:],
        ]
        list(plugin.normalize_record(broken, 6))
    functions = json.loads(record["tools"])
    functions[0]["function"]["parameters"] = {"type": "widget"}
    with pytest.raises(ValueError, match="parameter type"):
        list(plugin.normalize_record({**record, "tools": json.dumps(functions)}, 7))


def test_belebele_letter_prompt_records_answer_only() -> None:
    assert len(_LANGUAGES) == 122
    assert "zho_Hans" in _LANGUAGES
    assert parse_belebele_settings({}) == {"language": "zho_Hans", "split": "test"}
    assert parse_belebele_settings({"language": "eng_Latn"})["language"] == "eng_Latn"
    assert parse_belebele_settings({"language": "zho_Hant"})["language"] == "zho_Hant"
    with pytest.raises(ValueError, match="language"):
        parse_belebele_settings({"language": "zh"})
    with pytest.raises(ValueError, match="language"):
        parse_belebele_settings({"language": "xx"})
    with pytest.raises(ValueError, match="split"):
        parse_belebele_settings({"split": "train"})
    plugin = BelebeleNormalization(parse_belebele_settings(_BELEBELE))
    rows = _rows("belebele.jsonl")
    assert len(rows) >= 3
    expected = {"1": "A", "2": "B", "4": "D"}
    for record in rows:
        draft = list(plugin.normalize_record(record, 0))[0]
        letter = expected[record["correct_answer_num"]]
        identifier = f"belebele/zho_Hans/{record['question_number']}/{record['link']}"
        assert draft.session_id == identifier
        assert draft.turn_id == f"{identifier}:turn-1"
        assert draft.turn_order_key == 0
        assert "tools" not in draft.request
        options = [record[f"mc_answer{index}"] for index in range(1, 5)]
        lines = "\n".join(
            f"{label}. {option}" for label, option in zip(_LETTERS, options, strict=True)
        )
        assert draft.request["messages"] == [{
            "role": "user",
            "content": (
                f"{record['flores_passage']}\n\n{record['question']}\n{lines}\n"
                "Answer with the letter only."
            ),
        }]
        assert draft.recorded_response == {"role": "assistant", "content": letter}
        assert draft.reference_output_tokens.texts == (letter,)
        content = draft.request["messages"][0]["content"]
        assert record["correct_answer_num"] not in content
        assert "LINK_SENTINEL_DO_NOT_SEND" not in content
        assert "DS_SENTINEL_DO_NOT_SEND" not in content
        assert draft.metadata["license"] == "cc-by-sa-4.0"
        assert draft.metadata["language"] == "zho_Hans"
        assert draft.metadata["dialect"] == "zho_Hans"
        assert draft.metadata["link"] == record["link"]
        assert draft.metadata["question_number"] == record["question_number"]
        assert draft.metadata["ds"] == "DS_SENTINEL_DO_NOT_SEND"
        assert "correct_answer_num" not in draft.metadata


def test_belebele_rejects_bad_fields_and_integer_answer() -> None:
    plugin = BelebeleNormalization(parse_belebele_settings(_BELEBELE))
    record = _rows("belebele.jsonl")[0]
    with pytest.raises(ValueError, match="flores_passage"):
        list(plugin.normalize_record({**record, "flores_passage": ""}, 0))
    missing = dict(record)
    del missing["mc_answer3"]
    with pytest.raises(ValueError, match="mc_answer3"):
        list(plugin.normalize_record(missing, 1))
    with pytest.raises(ValueError, match="correct_answer_num"):
        list(plugin.normalize_record({**record, "correct_answer_num": "5"}, 2))
    with pytest.raises(ValueError, match="correct_answer_num"):
        list(plugin.normalize_record({**record, "correct_answer_num": "A"}, 3))
    with pytest.raises(TypeError, match="correct_answer_num"):
        list(plugin.normalize_record({**record, "correct_answer_num": 1}, 4))
    with pytest.raises(ValueError, match="dialect"):
        list(plugin.normalize_record({**record, "dialect": "eng_Latn"}, 5))
    with pytest.raises(ValueError, match="question_number"):
        list(plugin.normalize_record({**record, "question_number": True}, 6))
    stamped = datetime(2023, 7, 21, tzinfo=timezone.utc)
    draft = list(plugin.normalize_record({**record, "ds": stamped}, 7))[0]
    assert draft.metadata["ds"] == "2023-07-21T00:00:00+00:00"
    assert "2023-07-21" not in json.dumps(draft.request)


class _Source:
    def __init__(self, records):
        self.records = records
        self.fingerprint = "dataset-dig-2026-10-26"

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


async def test_text_mode_rejects_hermes_fc(run_context) -> None:
    record = _rows("hermes-fc.jsonl")[0]
    run = Run(name="hermes-text")
    ctx = run_context("normalization", {}, run)
    plugin = HermesFCNormalization(parse_hermes_settings({}))
    host = NormalizationHost(plugin, payloads=ctx.payloads, events=ctx.events)
    with pytest.raises(ValueError, match="hermes_fc"):
        async for _batch in host.transform(
            _Source([record]),
            NormalizationContext(ctx.base_dir, ctx.cancellation, tool_content="text"),
        ):
            pass


@pytest.mark.parametrize(
    ("name", "filename", "parser", "plugin_type", "settings"),
    [
        ("numinamath_cot", "numinamath-cot.jsonl", parse_numina_settings, NuminaMathCoTNormalization, _NUMINA),
        ("hermes_fc", "hermes-fc.jsonl", parse_hermes_settings, HermesFCNormalization, _HERMES),
        ("belebele", "belebele.jsonl", parse_belebele_settings, BelebeleNormalization, _BELEBELE),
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
    if name == "numinamath_cot":
        assert payload["messages"][0]["role"] == "user"
        assert "tools" not in payload
        assert payload["messages"][0]["content"].endswith("\\boxed{}.")
        assert "SOLUTION_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        assert "MESSAGES_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert "SOLUTION_SENTINEL_DO_NOT_SEND" in recorded["content"]
    elif name == "hermes_fc":
        assert any(message["role"] == "user" for message in payload["messages"])
        assert payload["tools"][0]["type"] == "function"
        assert payload["tools"][0]["function"]["parameters"]["type"] == "object"
        assert payload["tools"][0]["function"]["name"] == "get_camera_live_feed"
        assert any("<tool_call>" in message["content"] for message in payload["messages"])
        assert all("tool_calls" not in message for message in payload["messages"])
        assert "TOOLS_XML_SENTINEL" not in json.dumps(payload["messages"])
        assert "INSTRUCTION_SENTINEL" in json.dumps(payload["messages"])
        recorded = await _payload(ctx, rows[1], "recorded_response")
        assert "RECORDED_ANSWER" in recorded["content"]
    else:
        assert payload["messages"][0]["role"] == "user"
        assert "tools" not in payload
        assert payload["messages"][0]["content"].endswith("Answer with the letter only.")
        assert "LINK_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        assert "DS_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert recorded == {"role": "assistant", "content": "A"}
