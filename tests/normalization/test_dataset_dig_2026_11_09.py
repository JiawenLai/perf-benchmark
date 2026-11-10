from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest
import yaml

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import LoaderContext, NormalizationContext
from perf_benchmark.pipeline.contracts.normalization import TurnDraft
from perf_benchmark.pipeline.preparation.datasets import LoaderHost
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.preparation.streaming import NormalizationHost
from perf_benchmark.plugins import create_registry
from perf_benchmark.plugins.loader.hf_datasets import HFDatasetsLoader
from perf_benchmark.plugins.loader.hf_datasets import parse_settings as parse_loader_settings
from perf_benchmark.plugins.normalization.agenttrove import (
    AgentTroveNormalization,
    parse_settings as parse_agenttrove_settings,
)
from perf_benchmark.plugins.normalization.chinese_r1 import (
    ChineseR1Normalization,
    parse_settings as parse_chinese_settings,
)
from perf_benchmark.plugins.normalization.codefeedback import (
    CodeFeedbackNormalization,
    parse_settings as parse_codefeedback_settings,
)
from perf_benchmark.plugins.normalization.pubmedqa import (
    PubMedQANormalization,
    parse_settings as parse_pubmed_settings,
)
from perf_benchmark.plugins.normalization.qasper import (
    QasperNormalization,
    parse_settings as parse_qasper_settings,
)

ROOT = Path(__file__).resolve().parents[2]
_PLUGINS = ("agenttrove", "pubmedqa", "chinese_r1", "qasper", "codefeedback")
_UNRELEASED = (
    "medical_o1",
    "bespoke_stratos",
    "glaive_fc",
    "limo",
    "travelplanner",
    "s1k_1_1",
    "magicoder_oss",
    "aime_2024",
)
_AGENT = {"config": "default", "split": "train", "max_rows": 8}
_PUBMED = {"config": "pqa_labeled", "split": "train", "max_rows": None}
_CHINESE = {"config": "default", "split": "train", "max_rows": 8}
_QASPER = {"config": "qasper", "split": "validation", "max_rows": None, "max_context_chars": 4000}
_CODE = {"config": "default", "split": "train", "max_rows": 8, "lang": "python"}
_ARCHIVE = "/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets"
_DOWNLOAD = "PERF_BENCHMARK_DIG_2026_11_09_DOWNLOAD"
_ARCHIVE_FLAG = "PERF_BENCHMARK_DIG_2026_11_09_ARCHIVE"
_ALLOW_NON_MAC = "PERF_BENCHMARK_DIG_2026_11_09_ALLOW_NON_MAC"
_SCHEMA_TYPES = {"object", "string", "number", "integer", "array", "boolean", "null"}
_HUB_SPECS = (
    {
        "name": "agenttrove",
        "repo": "open-thoughts/AgentTrove",
        "config": "default",
        "split": "train",
    },
    {
        "name": "pubmedqa",
        "repo": "qiaojin/PubMedQA",
        "config": "pqa_labeled",
        "split": "train",
    },
    {
        "name": "chinese_r1",
        "repo": "Congliu/Chinese-DeepSeek-R1-Distill-data-110k",
        "config": "default",
        "split": "train",
    },
    # Main contains qasper.py. datasets 5 rejects that script. The parquet export
    # has no script; its only builder config is "default", with split validation.
    {
        "name": "qasper",
        "repo": "allenai/qasper",
        "config": "default",
        "split": "validation",
        "revision": "refs/convert/parquet",
    },
    {
        "name": "codefeedback",
        "repo": "m-a-p/CodeFeedback-Filtered-Instruction",
        "config": "default",
        "split": "train",
    },
)
_ARCHIVE_CASES = (
    ("agenttrove.jsonl", parse_agenttrove_settings, AgentTroveNormalization, _AGENT),
    ("pubmedqa.jsonl", parse_pubmed_settings, PubMedQANormalization, _PUBMED),
    ("chinese_r1.jsonl", parse_chinese_settings, ChineseR1Normalization, _CHINESE),
    ("qasper.jsonl", parse_qasper_settings, QasperNormalization, _QASPER),
    ("codefeedback.jsonl", parse_codefeedback_settings, CodeFeedbackNormalization, _CODE),
)


def _rows(name: str) -> list[dict]:
    path = ROOT / "examples" / "data" / name
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _source(plugin: str) -> str:
    return (ROOT / "perf_benchmark/plugins/normalization" / plugin / "__init__.py").read_text()


def _section(catalog: str, name: str, following: str | None = None) -> str:
    body = catalog.split(f"## `{name}`", 1)[1]
    if following is None:
        return body
    return body.split(f"## `{following}`", 1)[0]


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


def download_archive(root: Path, max_rows: int = 8, loader=None) -> dict[str, Path]:
    """Write a max_rows JSONL subset of each Hub dataset.

    The live call is flag-gated and Mac-gated. CI must not set the flag.
    ``loader`` exists so unit tests can prove the writer without calling the Hub.
    """
    if os.environ.get(_DOWNLOAD) != "1":
        raise RuntimeError(
            f"{_DOWNLOAD}=1 is required; this download is flag-gated so CI does not call the Hub"
        )
    if sys.platform != "darwin" and os.environ.get(_ALLOW_NON_MAC) != "1":
        raise RuntimeError(
            f"live download is Mac-gated; set {_ALLOW_NON_MAC}=1 only for an explicit non-Mac run"
        )
    if isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows <= 0:
        raise ValueError("max_rows must be a positive integer")
    root.mkdir(parents=True, exist_ok=True)
    load = loader or _stream_hub
    written: dict[str, Path] = {}
    for spec in _HUB_SPECS:
        path = root / f"{spec['name']}.jsonl"
        count = 0
        with path.open("w", encoding="utf-8") as handle:
            for row in load(spec, max_rows):
                handle.write(json.dumps(_jsonable(row), ensure_ascii=False) + "\n")
                count += 1
                if count >= max_rows:
                    break
        if count < 1:
            raise RuntimeError(f"no rows downloaded for {spec['name']}")
        written[spec["name"]] = path
    return written


def _stream_hub(spec: dict[str, str], max_rows: int):
    del max_rows
    import datasets

    datasets.disable_progress_bars()
    kwargs = {"split": spec["split"], "streaming": True}
    revision = spec.get("revision")
    if revision:
        kwargs["revision"] = revision
    # trust_remote_code cannot revive qasper.py. The parquet revision is script-free.
    return datasets.load_dataset(spec["repo"], spec["config"], **kwargs)


def _jsonable(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    item = getattr(value, "item", None)
    if callable(item):
        return _jsonable(item())
    if isinstance(value, bytes):
        return {"__bytes_present__": len(value)}
    raise TypeError(f"archive row value is not JSON: {type(value).__name__}")


def _normalize_archive(root: Path) -> None:
    for filename, parser, plugin_type, settings in _ARCHIVE_CASES:
        path = root / filename
        if not path.is_file():
            pytest.skip(f"missing {path}; this smoke does not call the Hub")
        rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        assert rows
        plugin = plugin_type(parser({**settings, "max_rows": len(rows)}))
        produced = 0
        for index, record in enumerate(rows):
            drafts = list(plugin.normalize_record(record, index))
            for draft in drafts:
                assert isinstance(draft, TurnDraft)
                if record.get("tools") in (None, "", []):
                    assert "tools" not in draft.request
            produced += len(drafts)
        assert produced >= 1


def test_catalog_resolves_dig_2026_11_09_plugins() -> None:
    registry = create_registry()
    names = registry.names("normalization")
    assert len(names) == 57
    for name in _PLUGINS:
        spec = registry.resolve("normalization", name)
        assert spec.stage == "normalization"
        assert spec.name == name
        assert name in names
    for name in (
        "openthoughts",
        "openr1_math",
        "opencodereasoning",
        "opencode_instruct",
        "aimo_validation_aime",
        "codeforces",
        "aya",
        "embedding",
        "rerank",
    ):
        assert name in names
    for name in _UNRELEASED:
        assert name not in names


def test_example_configs_bind_dig_2026_11_09_plugins() -> None:
    registry = create_registry()
    for name in _PLUGINS:
        config = yaml.safe_load((ROOT / "examples" / f"{name}.yaml").read_text())
        bound = registry.bind_pipeline(config["pipeline"])
        assert bound["normalization"].name == name
        assert bound["loader"].name == "hf-datasets"


def test_docs_name_sources_licenses_archive_and_fixtures() -> None:
    catalog = (ROOT / "docs" / "dataset-plugins.md").read_text()
    guide = (ROOT / "docs" / "user-guide.md").read_text()
    archive = (ROOT / "repository" / "datasets" / "README.md").read_text()
    for plugin in _PLUGINS:
        assert plugin in catalog
        assert plugin in guide
        assert plugin in archive
        assert f"{plugin}_norm" in catalog
    for source in (
        "https://huggingface.co/datasets/open-thoughts/AgentTrove",
        "https://huggingface.co/datasets/qiaojin/PubMedQA",
        "https://huggingface.co/datasets/Congliu/Chinese-DeepSeek-R1-Distill-data-110k",
        "https://huggingface.co/datasets/allenai/qasper",
        "https://huggingface.co/datasets/m-a-p/CodeFeedback-Filtered-Instruction",
    ):
        assert source in catalog
    assert _ARCHIVE in catalog
    assert _ARCHIVE in archive
    assert "不是 CLEAR 的唯一语料" in catalog
    assert _DOWNLOAD in catalog
    assert "不是 Formal" in catalog
    assert "live pass" in catalog
    agent = _section(catalog, "agenttrove", "pubmedqa")
    assert "Apache-2.0" in agent
    assert "conversations" in agent
    assert "max_rows" in agent
    assert "19.6" in agent
    assert "parquet" in agent
    assert "`agent`" in agent
    assert "不执行" in agent
    assert "dict" in agent
    pubmed = _section(catalog, "pubmedqa", "chinese_r1")
    assert "MIT" in pubmed
    assert "pqa_labeled" in pubmed
    assert "1,000" in pubmed
    assert "context.contexts" in pubmed
    assert "final_decision" in pubmed
    chinese = _section(catalog, "chinese_r1", "qasper")
    assert "Apache-2.0" in chinese
    assert "reasoning_content" in chinese
    assert "max_rows" in chinese
    assert "110,000" in chinese
    qasper = _section(catalog, "qasper", "codefeedback")
    assert "CC-BY-4.0" in qasper
    assert "https://creativecommons.org/licenses/by/4.0/" in qasper
    assert "refs/convert/parquet" in qasper
    assert "qasper.py" in qasper
    assert "不要传 `load_kwargs.name: qasper`" in qasper
    assert "builder config `default`" in qasper
    assert "validation" in qasper
    assert "281" in qasper
    assert "1,005" in qasper
    assert "max_context_chars" in qasper
    feedback = _section(catalog, "codefeedback")
    assert "Apache-2.0" in feedback
    assert "query" in feedback
    assert "max_rows" in feedback
    assert "`lang`" in feedback
    assert "不执行 `answer`" in feedback
    assert "Apache License 2.0" in feedback
    assert "knowledgator/PubmedQA" in feedback
    assert "modelscope.cn/datasets/allenai/qasper" in catalog
    assert "modelscope.cn/datasets/liucong/Chinese-DeepSeek-R1-Distill-data-110k" in catalog
    for plugin in _PLUGINS:
        source = _source(plugin)
        for banned in ("exec(", "eval(", "subprocess", "load_dataset", "os.system"):
            assert banned not in source
        for other in _PLUGINS:
            if other != plugin:
                assert f"normalization.{other}" not in source
    for name in _UNRELEASED:
        assert not (ROOT / "perf_benchmark/plugins/normalization" / name).exists()


def test_agenttrove_maps_conversations_and_does_not_execute_commands() -> None:
    with pytest.raises(ValueError, match="max_rows"):
        parse_agenttrove_settings({})
    assert parse_agenttrove_settings(_AGENT) == _AGENT
    with pytest.raises(ValueError, match="config"):
        parse_agenttrove_settings({"config": "metadata", "max_rows": 1})
    with pytest.raises(ValueError, match="split"):
        parse_agenttrove_settings({"split": "test", "max_rows": 1})
    with pytest.raises(ValueError, match="max_rows"):
        parse_agenttrove_settings({"max_rows": True})
    with pytest.raises(ValueError, match="unknown agenttrove"):
        parse_agenttrove_settings({"max_rows": 1, "execute": True})
    plugin = AgentTroveNormalization(parse_agenttrove_settings(_AGENT))
    rows = _rows("agenttrove.jsonl")
    assert len(rows) >= 3
    first = list(plugin.normalize_record(rows[0], 0))[0]
    assert isinstance(first, TurnDraft)
    assert first.session_id == "agenttrove/train/0"
    assert first.turn_id == "agenttrove/train/0:turn-1"
    assert "tools" not in first.request
    assert first.request["messages"] == [{"role": "user", "content": "USER_SENTINEL_ONE"}]
    assert first.recorded_response == {
        "role": "assistant",
        "content": "ASSISTANT_SENTINEL_DO_NOT_SEND",
    }
    blob = json.dumps(first.request)
    meta = json.dumps(first.metadata)
    for hidden in (
        "ASSISTANT_SENTINEL_DO_NOT_SEND",
        "INSTRUCTION_SENTINEL_DO_NOT_SEND",
        "VERIFIER_SENTINEL_DO_NOT_EXEC",
        "GROUND_TRUTH_SENTINEL_DO_NOT_SEND",
        "JUDGMENT_SENTINEL_DO_NOT_SEND",
        "TASK_BINARY_SENTINEL_DO_NOT_EXEC",
    ):
        assert hidden not in blob
        assert hidden not in meta
    assert first.metadata["instruction_present"] is True
    assert first.metadata["verifier_output_present"] is True
    assert first.metadata["task_binary_present"] is True
    assert first.metadata["original_source"] == "code_contests"
    assert first.metadata["license"] == "apache-2.0"
    second = list(plugin.normalize_record(rows[1], 1))[0]
    assert second.request["messages"] == [
        {"role": "user", "content": "USER_SENTINEL_TWO"},
        {"role": "assistant", "content": "TRAJECTORY_COMMAND_DO_NOT_EXEC"},
    ]
    assert second.recorded_response["content"] == "FINAL_ASSISTANT_DO_NOT_SEND"
    assert "FINAL_ASSISTANT_DO_NOT_SEND" not in json.dumps(second.request)
    third = list(plugin.normalize_record(rows[2], 2))[0]
    assert third.request["messages"][0] == {"role": "system", "content": "SYSTEM_SENTINEL"}
    assert third.request["messages"][1]["content"] == "USER_SENTINEL_THREE"
    capped = AgentTroveNormalization(parse_agenttrove_settings({"max_rows": 1}))
    assert list(capped.normalize_record(rows[1], 1)) == []
    assert list(capped.normalize_record(rows[0], 0))[0].session_id == "agenttrove/train/0"


def test_agenttrove_normalizes_tools_only_when_a_row_has_them() -> None:
    plugin = AgentTroveNormalization(parse_agenttrove_settings({"max_rows": 8}))
    record = _rows("agenttrove.jsonl")[0]
    with_tools = {
        **record,
        "tools": [{
            "name": "lookup",
            "description": "look up",
            "parameters": {
                "type": "dict",
                "properties": {
                    "limit": {"type": "float"},
                    "tags": {
                        "type": "list",
                        "items": {
                            "type": "dict",
                            "properties": {"n": {"type": "float"}},
                        },
                    },
                },
            },
        }],
    }
    draft = list(plugin.normalize_record(with_tools, 0))[0]
    tool = draft.request["tools"][0]
    assert tool["type"] == "function"
    assert tool["function"]["name"] == "lookup"
    parameters = tool["function"]["parameters"]
    assert parameters["type"] == "object"
    assert parameters["properties"]["limit"]["type"] == "number"
    assert parameters["properties"]["tags"]["type"] == "array"
    assert parameters["properties"]["tags"]["items"]["type"] == "object"
    assert parameters["properties"]["tags"]["items"]["properties"]["n"]["type"] == "number"
    assert _schema_types(parameters) <= _SCHEMA_TYPES
    assert "dict" not in _schema_types(parameters)
    assert "float" not in _schema_types(parameters)
    assert "list" not in _schema_types(parameters)
    assert "tools" not in list(plugin.normalize_record(record, 0))[0].request
    held = {
        "conversations": [
            {"role": "user", "content": "USER_SENTINEL"},
            {"role": "tool", "content": "TOOL_BODY_DO_NOT_EXEC"},
            {"role": "assistant", "content": "DONE_DO_NOT_SEND"},
        ],
    }
    kept = list(plugin.normalize_record(held, 1))[0]
    assert kept.request["messages"] == [{"role": "user", "content": "USER_SENTINEL"}]
    assert kept.metadata["held_tool_messages"] == 1
    assert "TOOL_BODY_DO_NOT_EXEC" not in json.dumps(kept.request)
    assert "TOOL_BODY_DO_NOT_EXEC" not in json.dumps(kept.metadata)
    with pytest.raises(ValueError, match="role"):
        list(plugin.normalize_record(
            {"conversations": [{"role": "human", "content": "hello"}]},
            2,
        ))
    with pytest.raises(ValueError, match="unsupported parameter type"):
        list(plugin.normalize_record(
            {
                **record,
                "tools": [{
                    "name": "lookup",
                    "parameters": {"type": "widget"},
                }],
            },
            3,
        ))


def test_pubmedqa_joins_contexts_and_records_the_answer() -> None:
    assert parse_pubmed_settings({}) == _PUBMED
    assert parse_pubmed_settings(_PUBMED) == _PUBMED
    with pytest.raises(ValueError, match="max_rows"):
        parse_pubmed_settings({"config": "pqa_artificial"})
    with pytest.raises(ValueError, match="max_rows"):
        parse_pubmed_settings({"config": "pqa_unlabeled"})
    assert parse_pubmed_settings({"config": "pqa_artificial", "max_rows": 8})["config"] == (
        "pqa_artificial"
    )
    with pytest.raises(ValueError, match="split"):
        parse_pubmed_settings({"split": "test"})
    with pytest.raises(ValueError, match="unknown pubmedqa"):
        parse_pubmed_settings({"solve": True})
    plugin = PubMedQANormalization(parse_pubmed_settings({}))
    rows = _rows("pubmedqa.jsonl")
    assert len(rows) >= 3
    first = list(plugin.normalize_record(rows[0], 0))[0]
    assert isinstance(first, TurnDraft)
    assert first.session_id == "pubmedqa/pqa_labeled/101"
    assert "tools" not in first.request
    assert first.request["messages"] == [{
        "role": "user",
        "content": "CONTEXT_SENTINEL_ONE\n\nCONTEXT_SENTINEL_TWO\n\nQuestion: QUESTION_SENTINEL_ONE",
    }]
    assert first.recorded_response == {
        "role": "assistant",
        "content": "LONG_ANSWER_SENTINEL_DO_NOT_SEND",
    }
    blob = json.dumps(first.request)
    meta = json.dumps(first.metadata)
    assert "LONG_ANSWER_SENTINEL_DO_NOT_SEND" not in blob
    assert "DECISION_SENTINEL_DO_NOT_SEND" not in blob
    assert "LABEL_SENTINEL_DO_NOT_SEND" not in blob
    assert "MESH_SENTINEL_DO_NOT_SEND" not in blob
    assert "REASONING_PRED_DO_NOT_SEND" not in blob
    assert "REASONING_FREE_DO_NOT_SEND" not in blob
    assert "LABEL_SENTINEL_DO_NOT_SEND" not in meta
    assert "MESH_SENTINEL_DO_NOT_SEND" not in meta
    assert first.metadata["final_decision"] == "DECISION_SENTINEL_DO_NOT_SEND"
    assert first.metadata["license"] == "mit"
    assert first.metadata["context_count"] == 2
    third = list(plugin.normalize_record(rows[2], 2))[0]
    assert third.session_id == "pubmedqa/pqa_labeled/103"
    assert third.metadata["context_count"] == 1
    assert "CONTEXT_SENTINEL_FOUR" in third.request["messages"][0]["content"]
    unlabeled = PubMedQANormalization(parse_pubmed_settings({
        "config": "pqa_unlabeled",
        "max_rows": 4,
    }))
    bare = {key: value for key, value in rows[1].items() if key != "final_decision"}
    recorded = list(unlabeled.normalize_record(bare, 0))[0]
    assert "final_decision" not in recorded.metadata
    assert recorded.session_id == "pubmedqa/pqa_unlabeled/102"
    assert "LONG_ANSWER_TWO_DO_NOT_SEND" not in json.dumps(recorded.request)
    capped = PubMedQANormalization(parse_pubmed_settings({"max_rows": 1}))
    assert list(capped.normalize_record(rows[1], 1)) == []


def test_pubmedqa_rejects_bad_context() -> None:
    plugin = PubMedQANormalization(parse_pubmed_settings({}))
    record = _rows("pubmedqa.jsonl")[0]
    with pytest.raises(ValueError, match="question"):
        list(plugin.normalize_record({**record, "question": ""}, 0))
    with pytest.raises(ValueError, match="long_answer"):
        list(plugin.normalize_record({**record, "long_answer": ""}, 1))
    with pytest.raises(TypeError, match="context"):
        list(plugin.normalize_record({**record, "context": ["abstract"]}, 2))
    with pytest.raises(ValueError, match="context.contexts"):
        list(plugin.normalize_record({**record, "context": {"contexts": []}}, 3))
    with pytest.raises(TypeError, match="pubid"):
        list(plugin.normalize_record({**record, "pubid": 1.5}, 4))
    with pytest.raises(TypeError, match="pubid"):
        list(plugin.normalize_record({**record, "pubid": True}, 5))


def test_chinese_r1_records_content_and_reasoning() -> None:
    with pytest.raises(ValueError, match="max_rows"):
        parse_chinese_settings({})
    assert parse_chinese_settings(_CHINESE) == _CHINESE
    with pytest.raises(ValueError, match="config"):
        parse_chinese_settings({"config": "sft", "max_rows": 1})
    with pytest.raises(ValueError, match="split"):
        parse_chinese_settings({"split": "test", "max_rows": 1})
    with pytest.raises(ValueError, match="unknown chinese_r1"):
        parse_chinese_settings({"max_rows": 1, "execute": True})
    plugin = ChineseR1Normalization(parse_chinese_settings(_CHINESE))
    rows = _rows("chinese_r1.jsonl")
    assert len(rows) >= 3
    first = list(plugin.normalize_record(rows[0], 0))[0]
    assert isinstance(first, TurnDraft)
    assert first.session_id == "chinese_r1/train/0"
    assert "tools" not in first.request
    assert first.request["messages"] == [{"role": "user", "content": "INPUT_SENTINEL_ONE"}]
    assert first.recorded_response == {
        "role": "assistant",
        "content": "REASONING_SENTINEL_DO_NOT_SEND\n\nCONTENT_SENTINEL_DO_NOT_SEND",
    }
    blob = json.dumps(first.request)
    meta = json.dumps(first.metadata)
    assert "CONTENT_SENTINEL_DO_NOT_SEND" not in blob
    assert "REASONING_SENTINEL_DO_NOT_SEND" not in blob
    assert "CONTENT_SENTINEL_DO_NOT_SEND" not in meta
    assert "REASONING_SENTINEL_DO_NOT_SEND" not in meta
    assert first.metadata["reasoning_present"] is True
    assert first.metadata["repo_name"] == "coig/neo"
    assert first.metadata["score"] == 8
    assert first.metadata["prompt_tokens_len"] == 9
    assert first.metadata["license"] == "apache-2.0"
    second = list(plugin.normalize_record(rows[1], 1))[0]
    assert second.recorded_response["content"] == "CONTENT_TWO_DO_NOT_SEND"
    assert "reasoning_present" not in second.metadata
    assert "CONTENT_TWO_DO_NOT_SEND" not in json.dumps(second.request)
    capped = ChineseR1Normalization(parse_chinese_settings({"max_rows": 1}))
    assert list(capped.normalize_record(rows[1], 1)) == []


def test_chinese_r1_rejects_bad_rows() -> None:
    plugin = ChineseR1Normalization(parse_chinese_settings({"max_rows": 8}))
    record = _rows("chinese_r1.jsonl")[0]
    with pytest.raises(ValueError, match="input"):
        list(plugin.normalize_record({**record, "input": ""}, 0))
    with pytest.raises(ValueError, match="content"):
        list(plugin.normalize_record({**record, "content": ""}, 1))
    with pytest.raises(TypeError, match="score"):
        list(plugin.normalize_record({**record, "score": True}, 2))
    with pytest.raises(TypeError, match="reasoning_content"):
        list(plugin.normalize_record({**record, "reasoning_content": 1}, 3))


def test_qasper_hub_stream_uses_the_parquet_export(monkeypatch) -> None:
    import datasets

    calls = []

    def fake_load(path, *args, **kwargs):
        calls.append((path, args, kwargs))
        return iter(())

    monkeypatch.setattr(datasets, "load_dataset", fake_load)
    qasper = next(item for item in _HUB_SPECS if item["name"] == "qasper")
    assert qasper["revision"] == "refs/convert/parquet"
    assert qasper["config"] == "default"
    _stream_hub(qasper, 8)
    path, args, kwargs = calls[0]
    assert path == "allenai/qasper"
    assert args == ("default",)
    assert kwargs == {
        "split": "validation",
        "streaming": True,
        "revision": "refs/convert/parquet",
    }
    assert "trust_remote_code" not in kwargs
    calls.clear()
    others = [item for item in _HUB_SPECS if item["name"] != "qasper"]
    for item in others:
        _stream_hub(item, 8)
    assert [call[1] for call in calls] == [(item["config"],) for item in others]
    assert all("revision" not in call[2] for call in calls)


def test_qasper_loader_settings_pin_the_parquet_revision() -> None:
    parsed = parse_loader_settings(
        {
            "dataset": "allenai/qasper",
            "split": "validation",
            "load_kwargs": {"revision": "refs/convert/parquet"},
        }
    )
    assert dict(parsed.load_kwargs) == {"revision": "refs/convert/parquet"}
    with pytest.raises(ValueError, match="cannot override"):
        parse_loader_settings(
            {
                "dataset": "allenai/qasper",
                "split": "validation",
                "load_kwargs": {"revision": "refs/convert/parquet", "streaming": True},
            }
        )


def test_qasper_expands_questions_and_truncates_the_paper() -> None:
    with pytest.raises(ValueError, match="max_context_chars"):
        parse_qasper_settings({})
    assert parse_qasper_settings(_QASPER) == _QASPER
    with pytest.raises(ValueError, match="no default config"):
        parse_qasper_settings({"config": "default", "max_context_chars": 20})
    with pytest.raises(ValueError, match="split"):
        parse_qasper_settings({"split": "dev", "max_context_chars": 20})
    assert parse_qasper_settings({
        "split": "train",
        "max_context_chars": 20,
    })["config"] == "qasper"
    with pytest.raises(ValueError, match="unknown qasper"):
        parse_qasper_settings({**_QASPER, "execute": True})
    plugin = QasperNormalization(parse_qasper_settings(_QASPER))
    rows = _rows("qasper.jsonl")
    assert len(rows) >= 3
    first = list(plugin.normalize_record(rows[0], 0))[0]
    assert isinstance(first, TurnDraft)
    assert first.session_id == "qasper/validation/paper-1/q-1"
    assert first.turn_id == "qasper/validation/paper-1/q-1:turn-1"
    assert "tools" not in first.request
    assert first.request["messages"] == [{
        "role": "user",
        "content": (
            "Title: TITLE_SENTINEL_ONE\n\nABSTRACT_SENTINEL_ONE\n\n"
            "Introduction\nFULL_TEXT_SENTINEL_ONE\n\nQuestion: QUESTION_SENTINEL_ONE"
        ),
    }]
    assert first.recorded_response == {
        "role": "assistant",
        "content": "SPAN_SENTINEL_DO_NOT_SEND",
    }
    blob = json.dumps(first.request)
    meta = json.dumps(first.metadata)
    recorded = json.dumps(first.recorded_response)
    for hidden in (
        "SPAN_SENTINEL_DO_NOT_SEND",
        "LATER_FREEFORM_DO_NOT_SEND",
        "EVIDENCE_SENTINEL_DO_NOT_SEND",
        "HIGHLIGHT_SENTINEL_DO_NOT_SEND",
        "LATER_EVIDENCE_DO_NOT_SEND",
        "FIGURE_CAPTION_DO_NOT_SEND",
        "FIGURE_FILE_DO_NOT_SEND",
    ):
        assert hidden not in blob
        assert hidden not in meta
    assert "LATER_FREEFORM_DO_NOT_SEND" not in recorded
    assert "EVIDENCE_SENTINEL_DO_NOT_SEND" not in recorded
    assert first.metadata["answer_count"] == 2
    assert first.metadata["truncated"] is False
    assert first.metadata["license"] == "cc-by-4.0"
    second = list(plugin.normalize_record(rows[1], 1))[0]
    assert second.recorded_response["content"] == "FREEFORM_SENTINEL_DO_NOT_SEND"
    assert "SPAN_TWO_DO_NOT_SEND" not in json.dumps(second.recorded_response)
    assert "EVIDENCE_TWO_DO_NOT_SEND" not in json.dumps(second.request)
    third = list(plugin.normalize_record(rows[2], 2))[0]
    assert third.recorded_response["content"] == "yes"
    assert "ABSTRACT_SENTINEL" not in third.request["messages"][0]["content"]
    assert "FULL_TEXT_SENTINEL_THREE" in third.request["messages"][0]["content"]
    assert "EVIDENCE_THREE_DO_NOT_SEND" not in json.dumps(third.request)
    assert "HIGHLIGHT_THREE_DO_NOT_SEND" not in json.dumps(third.metadata)
    long = {
        "id": "paper-long",
        "title": "T",
        "abstract": "HEAD" + ("x" * 80) + "TAIL_CUT",
        "full_text": {"section_name": [], "paragraphs": []},
        "qas": {
            "question": ["QUESTION_KEPT"],
            "question_id": ["q-long"],
            "answers": [{"answer": [{
                "unanswerable": False,
                "extractive_spans": [],
                "yes_no": None,
                "free_form_answer": "ANSWER_HELD",
                "evidence": ["EVIDENCE_HELD_DO_NOT_SEND"],
                "highlighted_evidence": [],
            }]}],
        },
    }
    short = QasperNormalization(parse_qasper_settings({"max_context_chars": 12}))
    clipped = list(short.normalize_record(long, 0))[0]
    text = clipped.request["messages"][0]["content"]
    assert "TAIL_CUT" not in text
    assert "QUESTION_KEPT" in text
    assert "ANSWER_HELD" not in text
    assert "EVIDENCE_HELD_DO_NOT_SEND" not in text
    assert clipped.metadata["truncated"] is True
    assert clipped.metadata["original_context_chars"] > 12
    expanded = {
        "id": "paper-many",
        "title": "TITLE_MANY",
        "abstract": "ABSTRACT_MANY",
        "qas": [
            {
                "question": "QUESTION_A",
                "question_id": "qa",
                "answers": [{
                    "free_form_answer": "ANSWER_A_DO_NOT_SEND",
                    "extractive_spans": [],
                    "yes_no": None,
                    "unanswerable": False,
                }],
            },
            {
                "question": "QUESTION_B",
                "question_id": "qb",
                "answers": [{
                    "free_form_answer": "",
                    "extractive_spans": [],
                    "yes_no": None,
                    "unanswerable": True,
                }],
            },
        ],
    }
    drafts = list(plugin.normalize_record(expanded, 4))
    assert [draft.session_id for draft in drafts] == [
        "qasper/validation/paper-many/qa",
        "qasper/validation/paper-many/qb",
    ]
    assert drafts[0].recorded_response["content"] == "ANSWER_A_DO_NOT_SEND"
    assert drafts[1].recorded_response["content"] == "unanswerable"
    assert "ANSWER_A_DO_NOT_SEND" not in json.dumps(drafts[0].request)
    capped = QasperNormalization(parse_qasper_settings({**_QASPER, "max_rows": 1}))
    assert list(capped.normalize_record(rows[1], 1)) == []


def test_qasper_rejects_bad_papers() -> None:
    plugin = QasperNormalization(parse_qasper_settings(_QASPER))
    record = _rows("qasper.jsonl")[0]
    with pytest.raises(ValueError, match="title"):
        list(plugin.normalize_record({**record, "title": ""}, 0))
    with pytest.raises(ValueError, match="qas.question"):
        list(plugin.normalize_record({**record, "qas": {"question": [], "question_id": []}}, 1))
    with pytest.raises(ValueError, match="align"):
        list(plugin.normalize_record({
            **record,
            "full_text": {"section_name": ["Only"], "paragraphs": []},
        }, 2))
    with pytest.raises(TypeError, match="free_form_answer"):
        broken = json.loads(json.dumps(record))
        broken["qas"]["answers"][0]["answer"][0]["free_form_answer"] = 1
        list(plugin.normalize_record(broken, 3))


def test_codefeedback_records_the_answer_and_filters_lang() -> None:
    with pytest.raises(ValueError, match="max_rows"):
        parse_codefeedback_settings({"lang": "python"})
    with pytest.raises(ValueError, match="lang"):
        parse_codefeedback_settings({"max_rows": 1, "lang": ""})
    assert parse_codefeedback_settings(_CODE) == _CODE
    assert parse_codefeedback_settings({"max_rows": 2})["lang"] is None
    with pytest.raises(ValueError, match="config"):
        parse_codefeedback_settings({"config": "filtered", "max_rows": 1})
    with pytest.raises(ValueError, match="unknown codefeedback"):
        parse_codefeedback_settings({**_CODE, "execute": True})
    plugin = CodeFeedbackNormalization(parse_codefeedback_settings(_CODE))
    rows = _rows("codefeedback.jsonl")
    assert len(rows) >= 3
    first = list(plugin.normalize_record(rows[0], 0))[0]
    assert isinstance(first, TurnDraft)
    assert first.session_id == "codefeedback/train/0"
    assert "tools" not in first.request
    assert first.request["messages"] == [{"role": "user", "content": "QUERY_SENTINEL_ONE"}]
    assert first.recorded_response == {
        "role": "assistant",
        "content": "ANSWER_CODE_SENTINEL_DO_NOT_EXEC\nprint(1)",
    }
    blob = json.dumps(first.request)
    meta = json.dumps(first.metadata)
    assert "ANSWER_CODE_SENTINEL_DO_NOT_EXEC" not in blob
    assert "print(1)" not in blob
    assert "ANSWER_CODE_SENTINEL_DO_NOT_EXEC" not in meta
    assert "print(1)" not in meta
    assert first.metadata["lang"] == "python"
    assert first.metadata["resource"] == "evolinstruct"
    assert first.metadata["license"] == "apache-2.0"
    other = {**rows[0], "lang": "java", "query": "JAVA_QUERY_SENTINEL"}
    assert list(plugin.normalize_record(other, 3)) == []
    kept = CodeFeedbackNormalization(parse_codefeedback_settings({"max_rows": 8}))
    java = list(kept.normalize_record(other, 3))[0]
    assert java.metadata["lang"] == "java"
    assert java.request["messages"][0]["content"] == "JAVA_QUERY_SENTINEL"
    capped = CodeFeedbackNormalization(parse_codefeedback_settings({**_CODE, "max_rows": 1}))
    assert list(capped.normalize_record(rows[1], 1)) == []


def test_codefeedback_rejects_bad_rows_without_running_code() -> None:
    plugin = CodeFeedbackNormalization(parse_codefeedback_settings(_CODE))
    record = _rows("codefeedback.jsonl")[0]
    with pytest.raises(ValueError, match="query"):
        list(plugin.normalize_record({**record, "query": ""}, 0))
    with pytest.raises(ValueError, match="answer"):
        list(plugin.normalize_record({**record, "answer": ""}, 1))
    with pytest.raises(TypeError, match="lang"):
        list(plugin.normalize_record({**record, "lang": 1}, 2))


async def _payload(ctx, row, name="request"):
    ctx.payloads.seal()
    ref = PayloadRef(row[f"{name}_payload_offset"], row[f"{name}_payload_bytes"])
    return json.loads(bytes(ctx.payloads.view(ref)))


@pytest.mark.parametrize(
    ("name", "filename", "parser", "plugin_type", "settings"),
    [
        ("agenttrove", "agenttrove.jsonl", parse_agenttrove_settings, AgentTroveNormalization, _AGENT),
        ("pubmedqa", "pubmedqa.jsonl", parse_pubmed_settings, PubMedQANormalization, _PUBMED),
        ("chinese_r1", "chinese_r1.jsonl", parse_chinese_settings, ChineseR1Normalization, _CHINESE),
        ("qasper", "qasper.jsonl", parse_qasper_settings, QasperNormalization, _QASPER),
        (
            "codefeedback",
            "codefeedback.jsonl",
            parse_codefeedback_settings,
            CodeFeedbackNormalization,
            _CODE,
        ),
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
    assert len(rows) == 3
    assert rows[0]["input_kind"] == "chat"
    assert rows[0]["context_mode"] == "snapshot"
    assert rows[0]["turn_order_key"] == 0
    payload = await _payload(ctx, rows[0])
    assert payload["messages"][0]["role"] in {"system", "user"}
    assert "tools" not in payload
    if name == "agenttrove":
        assert payload["messages"] == [{"role": "user", "content": "USER_SENTINEL_ONE"}]
        assert "VERIFIER_SENTINEL_DO_NOT_EXEC" not in json.dumps(payload)
        assert "TASK_BINARY_SENTINEL_DO_NOT_EXEC" not in json.dumps(payload)
        assert "ASSISTANT_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert recorded == {"role": "assistant", "content": "ASSISTANT_SENTINEL_DO_NOT_SEND"}
        assert rows[0]["session_id"] == "agenttrove/train/0"
    elif name == "pubmedqa":
        assert "CONTEXT_SENTINEL_ONE" in payload["messages"][0]["content"]
        assert "QUESTION_SENTINEL_ONE" in payload["messages"][0]["content"]
        assert "LONG_ANSWER_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        assert "DECISION_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        assert "MESH_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert recorded["content"] == "LONG_ANSWER_SENTINEL_DO_NOT_SEND"
        assert rows[0]["session_id"] == "pubmedqa/pqa_labeled/101"
    elif name == "chinese_r1":
        assert payload["messages"] == [{"role": "user", "content": "INPUT_SENTINEL_ONE"}]
        assert "CONTENT_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        assert "REASONING_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert recorded["content"] == (
            "REASONING_SENTINEL_DO_NOT_SEND\n\nCONTENT_SENTINEL_DO_NOT_SEND"
        )
        assert rows[0]["session_id"] == "chinese_r1/train/0"
    elif name == "qasper":
        assert "QUESTION_SENTINEL_ONE" in payload["messages"][0]["content"]
        assert "FULL_TEXT_SENTINEL_ONE" in payload["messages"][0]["content"]
        assert "EVIDENCE_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        assert "FIGURE_FILE_DO_NOT_SEND" not in json.dumps(payload)
        assert "SPAN_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert recorded["content"] == "SPAN_SENTINEL_DO_NOT_SEND"
        assert rows[0]["session_id"] == "qasper/validation/paper-1/q-1"
    else:
        assert payload["messages"] == [{"role": "user", "content": "QUERY_SENTINEL_ONE"}]
        assert "ANSWER_CODE_SENTINEL_DO_NOT_EXEC" not in json.dumps(payload)
        assert "print(1)" not in json.dumps(payload)
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert "print(1)" in recorded["content"]
        assert rows[0]["session_id"] == "codefeedback/train/0"


def test_archive_writer_is_gated_and_normalizes_without_calling_hub(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv(_DOWNLOAD, raising=False)
    with pytest.raises(RuntimeError, match=_DOWNLOAD):
        download_archive(tmp_path)
    monkeypatch.setenv(_DOWNLOAD, "1")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv(_ALLOW_NON_MAC, raising=False)
    with pytest.raises(RuntimeError, match="Mac-gated"):
        download_archive(tmp_path)
    monkeypatch.setenv(_ALLOW_NON_MAC, "1")

    def loader(spec, max_rows):
        assert spec["repo"]
        assert spec["config"]
        assert spec["split"]
        return iter(_rows(f"{spec['name']}.jsonl")[:max_rows])

    written = download_archive(tmp_path, max_rows=2, loader=loader)
    assert set(written) == set(_PLUGINS)
    for name, path in written.items():
        lines = [line for line in path.read_text().splitlines() if line.strip()]
        assert len(lines) == 2
        assert name in path.name
    _normalize_archive(tmp_path)


@pytest.mark.skipif(
    not os.environ.get(_ARCHIVE_FLAG),
    reason="archived subset CLEAR is opt-in; fixtures are not the sole CLEAR corpus",
)
def test_flagged_archive_normalizes_local_rows_without_hub() -> None:
    _normalize_archive(Path(os.environ[_ARCHIVE_FLAG]))


@pytest.mark.skipif(
    os.environ.get(_DOWNLOAD) != "1" or sys.platform != "darwin",
    reason="real Hub download is Mac-gated and flag-gated; fixtures are not the sole CLEAR",
)
def test_flagged_hub_download_archives_subset() -> None:
    root = Path(os.environ.get(_ARCHIVE_FLAG, _ARCHIVE))
    raw = os.environ.get("PERF_BENCHMARK_DIG_2026_11_09_MAX_ROWS", "8")
    max_rows = int(raw)
    download_archive(root, max_rows=max_rows)
    _normalize_archive(root)
