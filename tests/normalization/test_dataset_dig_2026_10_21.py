from __future__ import annotations

import json
import logging
from pathlib import Path

import pyarrow as pa
import pytest
import yaml

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import LoaderContext, NormalizationContext
from perf_benchmark.pipeline.contracts.normalization import RecordNormalizationError, TurnDraft
from perf_benchmark.pipeline.preparation.datasets import SOURCE_ORDER_COLUMN, LoaderHost
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.preparation.streaming import NormalizationHost
from perf_benchmark.plugins import create_registry
from perf_benchmark.plugins.loader.hf_datasets import HFDatasetsLoader
from perf_benchmark.plugins.loader.hf_datasets import parse_settings as parse_loader_settings
from perf_benchmark.plugins.normalization.multihop_rag import (
    MultiHopRAGNormalization,
    parse_settings as parse_multihop_settings,
)
from perf_benchmark.plugins.normalization.nemotron_agentic import (
    NemotronAgenticNormalization,
    parse_settings as parse_nemotron_settings,
)
from perf_benchmark.plugins.normalization.terminalbench_traj import (
    TerminalBenchTrajNormalization,
    parse_settings as parse_terminal_settings,
)
from perf_benchmark.plugins.normalization.toucan import (
    ToucanNormalization,
    parse_settings as parse_toucan_settings,
)

ROOT = Path(__file__).resolve().parents[2]
_PLUGINS = ("toucan", "nemotron_agentic", "terminalbench_traj", "multihop_rag")
_EXAMPLES = ("toucan", "nemotron-agentic", "terminalbench-traj", "multihop-rag")
_TOUCAN = {"config": "SFT", "max_isl": 16000, "max_rows": 8}
_NEMOTRON = {"split": "interactive_agent"}
_TERMINAL = {"max_isl": 20000}
_MULTIHOP = {"config": "MultiHopRAG", "max_evidence_chars": 400}


def _rows(name: str) -> list[dict]:
    path = ROOT / "examples" / "data" / name
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def test_catalog_resolves_day3_plugins() -> None:
    registry = create_registry()
    for name in _PLUGINS:
        spec = registry.resolve("normalization", name)
        assert spec.stage == "normalization"
        assert spec.name == name


def test_example_configs_bind_day3_plugins() -> None:
    registry = create_registry()
    for name in _EXAMPLES:
        config = yaml.safe_load((ROOT / "examples" / f"{name}.yaml").read_text())
        bound = registry.bind_pipeline(config["pipeline"])
        assert bound["normalization"].name in _PLUGINS


def test_toucan_sft_rows_become_openai_tools_snapshots() -> None:
    plugin = ToucanNormalization(parse_toucan_settings(_TOUCAN))
    rows = _rows("toucan.jsonl")
    assert len(rows) >= 3
    subsets = set()
    tool_counts = []
    for index, record in enumerate(rows):
        drafts = list(plugin.normalize_record(record, index))
        assert len(drafts) == 1
        draft = drafts[0]
        assert isinstance(draft, TurnDraft)
        assert draft.session_id == record["uuid"]
        assert draft.turn_id == f"{record['uuid']}:turn-1"
        assert draft.turn_order_key == 0
        assert draft.context_mode == "snapshot"
        request = draft.request
        assert request["tools"]
        assert any(message["role"] == "user" for message in request["messages"])
        assert any(message["role"] == "tool" for message in request["messages"])
        for tool in request["tools"]:
            assert tool["type"] == "function"
            assert tool["function"]["parameters"]["type"] == "object"
        final = json.loads(record["messages"])[-1]["content"]
        assert draft.recorded_response == {"role": "assistant", "content": final}
        assert all(message.get("content") != final for message in request["messages"])
        assert "question" not in draft.metadata
        assert record["question"] not in json.dumps(draft.metadata)
        subsets.add(draft.metadata["subset_name"])
        tool_counts.append(len(request["tools"]))
    assert len(subsets) >= 2
    assert max(tool_counts) >= 4


def test_toucan_accepts_parsed_objects_and_repairs_schema_types() -> None:
    plugin = ToucanNormalization(parse_toucan_settings(_TOUCAN))
    record = _rows("toucan.jsonl")[0]
    parsed = dict(record)
    parsed["messages"] = json.loads(record["messages"])
    tools = json.loads(record["tools"])
    tools[0]["function"]["parameters"] = {
        "type": "dict",
        "properties": json.dumps(
            {
                "score": json.dumps({"type": "float"}),
                "flags": {"type": "list", "items": {"type": "bool"}},
            }
        ),
    }
    parsed["tools"] = tools
    draft = list(plugin.normalize_record(parsed, 0))[0]
    schema = draft.request["tools"][0]["function"]["parameters"]
    assert schema["type"] == "object"
    assert schema["properties"]["score"]["type"] == "number"
    assert schema["properties"]["flags"]["type"] == "array"
    assert schema["properties"]["flags"]["items"]["type"] == "boolean"


def test_toucan_rejects_empty_messages_and_illegal_tools() -> None:
    plugin = ToucanNormalization(parse_toucan_settings(_TOUCAN))
    record = _rows("toucan.jsonl")[0]
    with pytest.raises(ValueError, match="messages"):
        list(plugin.normalize_record({**record, "messages": "[]"}, 0))
    with pytest.raises(TypeError, match="tools"):
        list(plugin.normalize_record({**record, "tools": json.dumps(["nope"])}, 0))
    with pytest.raises(ValueError, match="parameter"):
        tools = json.loads(record["tools"])
        tools[0]["function"]["parameters"] = {"type": "array"}
        list(plugin.normalize_record({**record, "tools": tools}, 0))
    with pytest.raises(ValueError, match="config"):
        parse_toucan_settings({**_TOUCAN, "config": "Qwen3"})


def test_toucan_row_cap_and_length_filter_include_tools(caplog) -> None:
    record = _rows("toucan.jsonl")[0]
    plugin = ToucanNormalization(parse_toucan_settings(_TOUCAN))
    kept = list(plugin.normalize_record(record, 0))[0]
    assert list(plugin.normalize_record(record, _TOUCAN["max_rows"])) == []
    limit = kept.metadata["isl_estimate"]
    bloated = json.loads(json.dumps(record))
    tools = json.loads(bloated["tools"])
    tools[0]["function"]["description"] += "x" * (limit * 8)
    bloated["tools"] = json.dumps(tools, ensure_ascii=False)
    capped = ToucanNormalization(parse_toucan_settings({**_TOUCAN, "max_isl": limit}))
    with caplog.at_level(logging.WARNING, logger="perf_benchmark.plugins.normalization.toucan"):
        assert list(capped.normalize_record(bloated, 0)) == []
    assert "reason=max_isl" in caplog.text
    assert list(capped.normalize_record(record, 0))


def test_nemotron_interactive_agent_snapshot_and_dirty_schema() -> None:
    plugin = NemotronAgenticNormalization(parse_nemotron_settings({}))
    assert plugin.settings["split"] == "interactive_agent"
    rows = _rows("nemotron-agentic.jsonl")
    assert len(rows) >= 3
    multi = 0
    for record in rows:
        draft = list(plugin.normalize_record(record, 0))[0]
        assert draft.session_id == record["uuid"]
        assert draft.turn_id == f"{record['uuid']}:turn-1"
        assert draft.turn_order_key == 0
        request = draft.request
        assert any(message["role"] == "user" for message in request["messages"])
        assert request["tools"][0]["function"]["parameters"]["type"] == "object"
        final = record["messages"][-1]["content"]
        assert draft.recorded_response["content"] == final
        assert all(message.get("content") != final for message in request["messages"])
        blob = json.dumps(request)
        assert "reasoning_content" not in blob
        assert draft.metadata["license"] == "cc-by-4.0"
        assert draft.metadata["reasoning"] == record["reasoning"]
        assert draft.metadata["split"] == "interactive_agent"
        multi = max(multi, sum(message["role"] == "user" for message in request["messages"]))
    assert multi >= 2
    dirty = json.loads(json.dumps(rows[0]))
    dirty["tools"][0]["function"]["parameters"] = {
        "properties": json.dumps(
            {
                "count": {"type": "float"},
                "nested": json.dumps({"type": "dict", "properties": {"item": {"type": "list"}}}),
            }
        ),
    }
    schema = list(plugin.normalize_record(dirty, 0))[0].request["tools"][0]["function"][
        "parameters"
    ]
    assert schema["type"] == "object"
    assert schema["properties"]["count"]["type"] == "number"
    assert schema["properties"]["nested"]["type"] == "object"
    assert schema["properties"]["nested"]["properties"]["item"]["type"] == "array"


def test_nemotron_rejects_missing_fields_and_tool_calling_split() -> None:
    plugin = NemotronAgenticNormalization(parse_nemotron_settings(_NEMOTRON))
    record = _rows("nemotron-agentic.jsonl")[0]
    with pytest.raises(ValueError, match="messages"):
        list(plugin.normalize_record({**record, "messages": []}, 0))
    with pytest.raises(ValueError, match="tools"):
        list(plugin.normalize_record({**record, "tools": []}, 0))
    with pytest.raises(ValueError, match="interactive_agent"):
        parse_nemotron_settings({"split": "tool_calling"})


def test_terminal_maps_steps_and_skips_empty(caplog) -> None:
    plugin = TerminalBenchTrajNormalization(parse_terminal_settings(_TERMINAL))
    rows = _rows("terminalbench-traj.jsonl")
    assert len(rows) >= 3
    kept = []
    agents = set()
    for index, record in enumerate(rows):
        drafts = list(plugin.normalize_record(json.loads(json.dumps(record)), index))
        if record["steps"] in ("null", "[]", None, ""):
            assert drafts == []
            continue
        assert len(drafts) == 1
        draft = drafts[0]
        assert draft.session_id == record["trial_id"]
        assert draft.turn_id == f"{record['trial_id']}:turn-1"
        assert draft.turn_order_key == 0
        assert "tools" not in draft.request
        blob = json.dumps(draft.request)
        assert "[tool fn=" in blob
        assert "[obs]" in blob
        assert draft.metadata["agent"] == record["agent"]
        assert draft.metadata["task_name"] == record["task_name"]
        assert draft.metadata["model"] == record["model"]
        assert draft.metadata["reward"] == record["reward"]
        agents.add(record["agent"])
        kept.append((record, draft))
    assert len(agents) >= 2
    declared = next(item for item in kept if item[0]["input_tokens"] is not None)
    assert declared[1].metadata["isl_source"] == "input_tokens"
    assert declared[1].metadata["isl_estimate"] == int(declared[0]["input_tokens"])
    estimated = next(item for item in kept if item[0]["input_tokens"] is None)
    assert estimated[1].metadata["isl_source"] == "estimate"
    assert estimated[1].metadata["isl_estimate"] > 0
    empty = dict(rows[-1])
    empty["steps"] = "[]"
    # A prior Run can leave the perf_benchmark logger at WARNING with propagate
    # off. Set this plugin logger explicitly so the skip line is still captured.
    with caplog.at_level(
        logging.INFO,
        logger="perf_benchmark.plugins.normalization.terminalbench_traj",
    ):
        assert list(plugin.normalize_record(empty, 0)) == []
    assert "reason=empty_steps" in caplog.text


def test_terminal_null_tokens_are_not_zero_and_list_commands_are_text() -> None:
    plugin = TerminalBenchTrajNormalization(parse_terminal_settings({"max_isl": 1}))
    record = next(row for row in _rows("terminalbench-traj.jsonl") if row["input_tokens"] is None)
    assert list(plugin.normalize_record(dict(record), 0)) == []
    wide = TerminalBenchTrajNormalization(parse_terminal_settings(_TERMINAL))
    listed = dict(record)
    steps = json.loads(record["steps"])
    steps.append(
        {
            "src": "agent",
            "msg": "Run a shell list.",
            "tools": [{"fn": "shell", "cmd": ["bash", "-lc", "echo hi"]}],
            "obs": "hi",
        }
    )
    listed["steps"] = steps
    draft = list(wide.normalize_record(listed, 0))[0]
    assert "bash -lc echo hi" in json.dumps(draft.request)
    assert "tools" not in draft.request
    with pytest.raises(ValueError, match="JSON list"):
        list(wide.normalize_record({**record, "steps": "not-json"}, 0))
    with pytest.raises(ValueError, match="src"):
        broken = json.loads(record["steps"])
        broken[0]["src"] = "oracle"
        list(wide.normalize_record({**record, "steps": broken}, 0))
    with pytest.raises(ValueError, match="whole number"):
        list(wide.normalize_record({**record, "input_tokens": 1.5}, 0))


def test_terminal_length_filter_precedes_excluded_step_parsing() -> None:
    plugin = TerminalBenchTrajNormalization(parse_terminal_settings(_TERMINAL))
    kept = dict(_rows("terminalbench-traj.jsonl")[0])
    excluded = {
        **kept,
        "trial_id": "excluded-large-trajectory",
        "input_tokens": 1_689_543,
        "steps": json.dumps([
            {"src": "user", "msg": "Run the task.", "tools": None, "obs": None},
            {"src": "system", "msg": "", "tools": None, "obs": None},
        ]),
    }
    batch = pa.RecordBatch.from_pylist([
        {**kept, SOURCE_ORDER_COLUMN: 0},
        {**excluded, SOURCE_ORDER_COLUMN: 1},
    ])
    (draft,) = plugin.normalize_batch(batch)
    assert draft.session_id == kept["trial_id"]
    included_bad = pa.RecordBatch.from_pylist([
        {**excluded, "input_tokens": 100, SOURCE_ORDER_COLUMN: 0},
    ])
    with pytest.raises(RecordNormalizationError, match="step has no text"):
        list(plugin.normalize_batch(included_bad))


def test_multihop_evidence_truncation_keeps_answer_out_of_chat() -> None:
    plugin = MultiHopRAGNormalization(parse_multihop_settings(_MULTIHOP))
    rows = _rows("multihop-rag.jsonl")
    assert len(rows) >= 3
    saw_evidence = saw_empty = saw_truncated = False
    for index, record in enumerate(rows):
        draft = list(plugin.normalize_record(record, index))[0]
        assert draft.session_id == f"multihop_rag-{index}"
        assert draft.turn_id == f"multihop_rag-{index}:turn-1"
        assert draft.turn_order_key == 0
        content = draft.request["messages"][0]["content"]
        assert draft.request["messages"][0]["role"] == "user"
        assert "tools" not in draft.request
        assert len(draft.request["messages"]) == 1
        assert record["query"] in content
        assert draft.reference_output_tokens.texts == (record["answer"],)
        assert draft.metadata["question_type"] == record["question_type"]
        assert "answer" not in draft.metadata
        if record["evidence_list"]:
            saw_evidence = True
            assert draft.metadata["original_evidence_chars"] > 0
            if draft.metadata["truncated"]:
                saw_truncated = True
                assert content.endswith(f"Question: {record['query']}")
        else:
            saw_empty = True
            assert content == record["query"]
            assert draft.metadata["truncated"] is False
            assert draft.metadata["original_evidence_chars"] == 0
            assert record["answer"] not in content
    assert saw_evidence and saw_empty and saw_truncated
    sentinel = dict(rows[0])
    sentinel["answer"] = "ANSWER_SENTINEL_DO_NOT_SEND"
    draft = list(plugin.normalize_record(sentinel, 0))[0]
    assert "ANSWER_SENTINEL_DO_NOT_SEND" not in json.dumps(draft.request)
    with pytest.raises(ValueError, match="query"):
        list(plugin.normalize_record({**rows[0], "query": None}, 0))
    empty = dict(rows[0])
    empty["evidence_list"] = []
    assert (
        list(plugin.normalize_record(empty, 3))[0].request["messages"][0]["content"]
        == empty["query"]
    )
    missing = dict(rows[0])
    missing["evidence_list"] = None
    assert list(plugin.normalize_record(missing, 4))[0].metadata["original_evidence_chars"] == 0
    with pytest.raises(ValueError, match="MultiHopRAG"):
        parse_multihop_settings({"config": "corpus", "max_evidence_chars": 400})


class _Source:
    def __init__(self, records):
        self.records = records
        self.fingerprint = "dataset-dig-day3"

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


async def _normalize(plugin_type, parser, records, run_context, settings):
    run = Run(name="dataset-dig-day3")
    ctx = run_context("normalization", settings, run)
    plugin = plugin_type(parser(settings))
    host = NormalizationHost(plugin, payloads=ctx.payloads, events=ctx.events)
    rows = []
    async for batch in host.transform(
        _Source(records), NormalizationContext(ctx.base_dir, ctx.cancellation)
    ):
        rows.extend(batch.to_pylist())
    return rows, ctx


async def _payload(ctx, row, name="request"):
    ctx.payloads.seal()
    ref = PayloadRef(row[f"{name}_payload_offset"], row[f"{name}_payload_bytes"])
    return json.loads(bytes(ctx.payloads.view(ref)))


async def test_text_mode_rejects_tool_calling_datasets(run_context) -> None:
    record = _rows("toucan.jsonl")[0]
    _, _ctx = await _expect_text_rejection(
        ToucanNormalization,
        parse_toucan_settings,
        [record],
        run_context,
        _TOUCAN,
        "toucan",
    )
    nemo = _rows("nemotron-agentic.jsonl")[0]
    await _expect_text_rejection(
        NemotronAgenticNormalization,
        parse_nemotron_settings,
        [nemo],
        run_context,
        _NEMOTRON,
        "nemotron_agentic",
    )


async def _expect_text_rejection(plugin_type, parser, records, run_context, settings, name):
    run = Run(name="dataset-dig-day3")
    ctx = run_context("normalization", settings, run)
    plugin = plugin_type(parser(settings))
    host = NormalizationHost(plugin, payloads=ctx.payloads, events=ctx.events)
    with pytest.raises(ValueError, match=name):
        async for _batch in host.transform(
            _Source(records),
            NormalizationContext(ctx.base_dir, ctx.cancellation, tool_content="text"),
        ):
            pass
    return None, ctx


@pytest.mark.parametrize(
    ("name", "filename", "parser", "plugin_type", "settings", "kept"),
    [
        ("toucan", "toucan.jsonl", parse_toucan_settings, ToucanNormalization, _TOUCAN, 3),
        (
            "nemotron_agentic",
            "nemotron-agentic.jsonl",
            parse_nemotron_settings,
            NemotronAgenticNormalization,
            _NEMOTRON,
            3,
        ),
        (
            "terminalbench_traj",
            "terminalbench-traj.jsonl",
            parse_terminal_settings,
            TerminalBenchTrajNormalization,
            _TERMINAL,
            2,
        ),
        (
            "multihop_rag",
            "multihop-rag.jsonl",
            parse_multihop_settings,
            MultiHopRAGNormalization,
            _MULTIHOP,
            3,
        ),
    ],
)
async def test_jsonl_fixture_prepares_offline(
    name,
    filename,
    parser,
    plugin_type,
    settings,
    kept,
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
    loader = HFDatasetsLoader(
        parse_loader_settings(
            {
                "dataset": "json",
                "data_files": [str(ROOT / "examples" / "data" / filename)],
                "split": "train",
                "cache_dir": str(tmp_path / name),
                "batch_rows": 8,
            }
        )
    )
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
    assert len(rows) == kept
    assert rows[0]["input_kind"] == "chat"
    assert rows[0]["context_mode"] == "snapshot"
    assert rows[0]["turn_order_key"] == 0
    payload = await _payload(ctx, rows[0])
    assert payload["messages"]
    assert payload["messages"][0]["role"] in {"system", "user"}
    if name in {"toucan", "nemotron_agentic"}:
        assert payload["tools"][0]["type"] == "function"
        assert payload["tools"][0]["function"]["parameters"]["type"] == "object"
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert recorded["role"] == "assistant"
        assert recorded["content"] not in json.dumps(payload["messages"])
    else:
        assert "tools" not in payload
    if name == "terminalbench_traj":
        assert any(row["estimated_input_tokens"] == 13556 for row in rows)
        assert any(row["estimated_input_tokens"] not in {0, 13556} for row in rows)
        assert any(json.loads(row["metadata_json"])["isl_source"] == "estimate" for row in rows)
    if name == "multihop_rag":
        payloads = [await _payload(ctx, row) for row in rows]
        assert all("tools" not in payload for payload in payloads)
        contents = [payload["messages"][0]["content"] for payload in payloads]
        assert any(not content.startswith("[") for content in contents)
        assert any("Question:" in content for content in contents)
