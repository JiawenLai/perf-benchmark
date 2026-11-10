from __future__ import annotations

import hashlib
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
from perf_benchmark.plugins.normalization.opencode_instruct import (
    OpenCodeInstructNormalization,
    parse_settings as parse_oci_settings,
)
from perf_benchmark.plugins.normalization.opencodereasoning import (
    OpenCodeReasoningNormalization,
    parse_settings as parse_ocr_settings,
)
from perf_benchmark.plugins.normalization.openr1_math import (
    OpenR1MathNormalization,
    parse_settings as parse_openr1_settings,
)
from perf_benchmark.plugins.normalization.openthoughts import (
    OpenThoughtsNormalization,
    parse_settings as parse_openthoughts_settings,
)

ROOT = Path(__file__).resolve().parents[2]
_PLUGINS = ("openthoughts", "openr1_math", "opencodereasoning", "opencode_instruct")
_OPEN_THOUGHTS = {"config": "default", "split": "train", "max_rows": 8}
_OPENR1 = {"config": "default", "split": "train", "max_rows": 8}
_OCR = {
    "config": "split_0",
    "split": "split_0",
    "max_rows": 8,
    "difficulty": "UNKNOWN_DIFFICULTY",
}
_OCI = {"config": "train", "split": "train", "max_rows": 8, "domain": "generic"}
_ARCHIVE = "/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets"
_DOWNLOAD = "PERF_BENCHMARK_DIG_2026_11_08_DOWNLOAD"
_ARCHIVE_FLAG = "PERF_BENCHMARK_DIG_2026_11_08_ARCHIVE"
_ALLOW_NON_MAC = "PERF_BENCHMARK_DIG_2026_11_08_ALLOW_NON_MAC"
_HUB_SPECS = (
    {
        "name": "openthoughts",
        "repo": "open-thoughts/OpenThoughts-114k",
        "config": "default",
        "split": "train",
    },
    {
        "name": "openr1_math",
        "repo": "open-r1/OpenR1-Math-220k",
        "config": "default",
        "split": "train",
    },
    {
        "name": "opencodereasoning",
        "repo": "nvidia/OpenCodeReasoning",
        "config": "split_0",
        "split": "split_0",
    },
    {
        "name": "opencode_instruct",
        "repo": "nvidia/OpenCodeInstruct",
        "config": "train",
        "split": "train",
    },
)
_ARCHIVE_CASES = (
    ("openthoughts.jsonl", parse_openthoughts_settings, OpenThoughtsNormalization, _OPEN_THOUGHTS),
    ("openr1_math.jsonl", parse_openr1_settings, OpenR1MathNormalization, _OPENR1),
    ("opencodereasoning.jsonl", parse_ocr_settings, OpenCodeReasoningNormalization, _OCR),
    ("opencode_instruct.jsonl", parse_oci_settings, OpenCodeInstructNormalization, _OCI),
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
    return datasets.load_dataset(
        spec["repo"],
        spec["config"],
        split=spec["split"],
        streaming=True,
    )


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
                assert "tools" not in draft.request
            produced += len(drafts)
        assert produced >= 1


def test_catalog_resolves_dig_2026_11_08_plugins() -> None:
    registry = create_registry()
    names = registry.names("normalization")
    assert len(names) == 57
    for name in _PLUGINS:
        spec = registry.resolve("normalization", name)
        assert spec.stage == "normalization"
        assert spec.name == name
        assert name in names
    for name in ("aimo_validation_aime", "codeforces", "aya", "embedding", "rerank"):
        assert name in names


def test_example_configs_bind_dig_2026_11_08_plugins() -> None:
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
    for source in (
        "https://huggingface.co/datasets/open-thoughts/OpenThoughts-114k",
        "https://huggingface.co/datasets/open-r1/OpenR1-Math-220k",
        "https://huggingface.co/datasets/nvidia/OpenCodeReasoning",
        "https://huggingface.co/datasets/nvidia/OpenCodeInstruct",
    ):
        assert source in catalog
    assert _ARCHIVE in catalog
    assert _ARCHIVE in archive
    assert "不是 CLEAR 的唯一语料" in catalog
    assert _DOWNLOAD in catalog
    assert "Formal" in catalog
    thoughts = _section(catalog, "openthoughts", "openr1_math")
    assert "Apache-2.0" in thoughts
    assert "metadata" in thoughts
    assert "conversations" in thoughts
    assert "max_rows" in thoughts
    math = _section(catalog, "openr1_math", "opencodereasoning")
    assert "Apache-2.0" in math
    assert "generations" in math
    assert "extended" in math
    reasoning = _section(catalog, "opencodereasoning", "opencode_instruct")
    assert "CC-BY-4.0" in reasoning
    assert "https://creativecommons.org/licenses/by/4.0/" in reasoning
    assert "Hub 没有名为 `default` 的 config" in reasoning
    assert "不执行 `solution`" in reasoning
    assert "UNKNOWN_DIFFICULTY" in reasoning
    instruct = _section(catalog, "opencode_instruct")
    assert "CC-BY-4.0" in instruct
    assert "https://creativecommons.org/licenses/by/4.0/" in instruct
    assert "Hub 没有名为 `default` 的 config" in instruct
    assert "不执行 `unit_tests`" in instruct
    assert "generic" in instruct
    assert "modelscope.cn/datasets/nv-community/OpenCodeInstruct" in catalog
    for plugin in _PLUGINS:
        source = _source(plugin)
        for banned in ("exec(", "eval(", "subprocess", "load_dataset", "os.system"):
            assert banned not in source
        for other in _PLUGINS:
            if other != plugin:
                assert f"normalization.{other}" not in source


def test_openthoughts_maps_conversations_and_holds_assistant_text() -> None:
    with pytest.raises(ValueError, match="max_rows"):
        parse_openthoughts_settings({})
    assert parse_openthoughts_settings(_OPEN_THOUGHTS) == _OPEN_THOUGHTS
    with pytest.raises(ValueError, match="metadata"):
        parse_openthoughts_settings({"config": "metadata", "max_rows": 1})
    with pytest.raises(ValueError, match="config"):
        parse_openthoughts_settings({"config": "train", "max_rows": 1})
    with pytest.raises(ValueError, match="split"):
        parse_openthoughts_settings({"split": "test", "max_rows": 1})
    with pytest.raises(ValueError, match="max_rows"):
        parse_openthoughts_settings({"max_rows": 0})
    with pytest.raises(ValueError, match="max_rows"):
        parse_openthoughts_settings({"max_rows": True})
    with pytest.raises(ValueError, match="unknown openthoughts"):
        parse_openthoughts_settings({"max_rows": 1, "solve": True})
    plugin = OpenThoughtsNormalization(parse_openthoughts_settings(_OPEN_THOUGHTS))
    rows = _rows("openthoughts.jsonl")
    assert len(rows) >= 3
    drafts = [list(plugin.normalize_record(record, index))[0] for index, record in enumerate(rows)]
    assert all(isinstance(draft, TurnDraft) for draft in drafts)
    first = drafts[0]
    assert first.session_id == "openthoughts/train/0"
    assert first.turn_id == "openthoughts/train/0:turn-1"
    assert first.turn_order_key == 0
    assert "tools" not in first.request
    assert first.request["messages"] == [
        {"role": "system", "content": "SYSTEM_SENTINEL"},
        {"role": "user", "content": "USER_SENTINEL_ONE"},
    ]
    assert first.recorded_response == {
        "role": "assistant",
        "content": "ASSISTANT_SENTINEL_DO_NOT_SEND",
    }
    blob = json.dumps(first.request)
    assert "ASSISTANT_SENTINEL_DO_NOT_SEND" not in blob
    assert "TEST_CASE_SENTINEL_DO_NOT_RUN" not in blob
    assert "TEST_CASE_SENTINEL_DO_NOT_RUN" not in json.dumps(first.metadata)
    assert first.metadata["license"] == "apache-2.0"
    assert drafts[1].request["messages"] == [{"role": "user", "content": "USER_SENTINEL_TWO"}]
    assert "system" not in {message["role"] for message in drafts[1].request["messages"]}
    assert drafts[2].session_id == "openthoughts/train/2"
    multi = {
        "system": "SYSTEM_SENTINEL",
        "conversations": [
            {"from": "user", "value": "USER_A"},
            {"from": "assistant", "value": "EARLIER_ASSISTANT_DO_NOT_SEND"},
            {"from": "user", "value": "USER_B"},
            {"from": "assistant", "value": "FINAL_ASSISTANT_DO_NOT_SEND"},
        ],
    }
    held = list(plugin.normalize_record(multi, 3))[0]
    assert held.request["messages"] == [
        {"role": "system", "content": "SYSTEM_SENTINEL"},
        {"role": "user", "content": "USER_A"},
        {"role": "user", "content": "USER_B"},
    ]
    assert held.recorded_response["content"] == "FINAL_ASSISTANT_DO_NOT_SEND"
    assert held.metadata["earlier_assistant_messages"] == 1
    request_blob = json.dumps(held.request)
    assert "EARLIER_ASSISTANT_DO_NOT_SEND" not in request_blob
    assert "FINAL_ASSISTANT_DO_NOT_SEND" not in request_blob
    capped = OpenThoughtsNormalization(parse_openthoughts_settings({"max_rows": 1}))
    assert list(capped.normalize_record(rows[1], 1)) == []
    assert list(capped.normalize_record(rows[0], 0))[0].session_id == "openthoughts/train/0"


def test_openthoughts_rejects_bad_conversations() -> None:
    plugin = OpenThoughtsNormalization(parse_openthoughts_settings({"max_rows": 8}))
    record = _rows("openthoughts.jsonl")[0]
    with pytest.raises(ValueError, match="conversations"):
        list(plugin.normalize_record({**record, "conversations": []}, 0))
    with pytest.raises(TypeError, match="conversations entries"):
        list(plugin.normalize_record({**record, "conversations": ["user"]}, 1))
    with pytest.raises(ValueError, match="from"):
        list(
            plugin.normalize_record(
                {
                    **record,
                    "conversations": [{"from": "human", "value": "hello"}],
                },
                2,
            )
        )
    with pytest.raises(ValueError, match="value"):
        list(
            plugin.normalize_record(
                {
                    **record,
                    "conversations": [{"from": "user", "value": ""}],
                },
                3,
            )
        )
    with pytest.raises(ValueError, match="user message"):
        list(
            plugin.normalize_record(
                {
                    **record,
                    "conversations": [{"from": "assistant", "value": "only-assistant"}],
                },
                4,
            )
        )
    with pytest.raises(TypeError, match="system"):
        list(plugin.normalize_record({**record, "system": 1}, 5))


def test_openr1_math_records_the_first_generation_only() -> None:
    with pytest.raises(ValueError, match="max_rows"):
        parse_openr1_settings({})
    assert parse_openr1_settings(_OPENR1) == _OPENR1
    with pytest.raises(ValueError, match="all and extended"):
        parse_openr1_settings({"config": "all", "max_rows": 1})
    with pytest.raises(ValueError, match="all and extended"):
        parse_openr1_settings({"config": "extended", "max_rows": 1})
    with pytest.raises(ValueError, match="config"):
        parse_openr1_settings({"config": "metadata", "max_rows": 1})
    with pytest.raises(ValueError, match="split"):
        parse_openr1_settings({"split": "test", "max_rows": 1})
    with pytest.raises(ValueError, match="unknown openr1_math"):
        parse_openr1_settings({"max_rows": 1, "execute": True})
    plugin = OpenR1MathNormalization(parse_openr1_settings(_OPENR1))
    rows = _rows("openr1_math.jsonl")
    assert len(rows) >= 3
    first = list(plugin.normalize_record(rows[0], 0))[0]
    assert isinstance(first, TurnDraft)
    assert first.session_id == "openr1_math/train/uuid-sentinel-1"
    assert first.turn_id == "openr1_math/train/uuid-sentinel-1:turn-1"
    assert "tools" not in first.request
    assert first.request["messages"] == [{"role": "user", "content": "PROBLEM_SENTINEL"}]
    assert first.recorded_response == {
        "role": "assistant",
        "content": "GENERATION_SENTINEL_DO_NOT_SEND",
    }
    blob = json.dumps(first.request)
    meta = json.dumps(first.metadata)
    for hidden in (
        "GENERATION_SENTINEL_DO_NOT_SEND",
        "LATER_GENERATION_SENTINEL_DO_NOT_SEND",
        "SOLUTION_SENTINEL_DO_NOT_SEND",
        "ANSWER_SENTINEL_DO_NOT_SEND",
        "OTHER_USER_SENTINEL_DO_NOT_SEND",
        "MESSAGE_ASSISTANT_SENTINEL_DO_NOT_SEND",
    ):
        assert hidden not in blob
    assert "LATER_GENERATION_SENTINEL_DO_NOT_SEND" not in json.dumps(first.recorded_response)
    assert "LATER_GENERATION_SENTINEL_DO_NOT_SEND" not in meta
    assert "SOLUTION_SENTINEL_DO_NOT_SEND" not in meta
    assert first.metadata["generations_count"] == 2
    assert first.metadata["correctness_count"] == 1
    assert first.metadata["problem_type"] == "Algebra"
    assert first.metadata["source"] == "olympiads"
    assert first.metadata["license"] == "apache-2.0"
    second = list(plugin.normalize_record(rows[1], 1))[0]
    assert second.request["messages"] == [{"role": "user", "content": "FALLBACK_USER_SENTINEL"}]
    assert second.recorded_response["content"] == "GEN_TWO_DO_NOT_SEND"
    assert "IGNORED_ASSISTANT_DO_NOT_SEND" not in json.dumps(second.request)
    assert "SOLUTION_TWO_DO_NOT_SEND" not in json.dumps(second.request)
    third = list(plugin.normalize_record(rows[2], 2))[0]
    assert third.recorded_response is None
    assert third.metadata["generations_count"] == 0
    assert "SHOULD_NOT_SEND" not in json.dumps(third.request)
    unlabeled = {key: value for key, value in rows[0].items() if key != "uuid"}
    hashed = list(plugin.normalize_record(unlabeled, 4))[0]
    digest = hashlib.sha256(b"PROBLEM_SENTINEL").hexdigest()
    assert hashed.session_id == f"openr1_math/train/{digest}"
    capped = OpenR1MathNormalization(parse_openr1_settings({"max_rows": 1}))
    assert list(capped.normalize_record(rows[1], 1)) == []


def test_openr1_math_rejects_bad_generations() -> None:
    plugin = OpenR1MathNormalization(parse_openr1_settings({"max_rows": 8}))
    record = _rows("openr1_math.jsonl")[0]
    with pytest.raises(ValueError, match="problem or the first user message"):
        list(plugin.normalize_record({"problem": "", "messages": []}, 0))
    with pytest.raises(TypeError, match="problem"):
        list(plugin.normalize_record({**record, "problem": 1}, 1))
    with pytest.raises(TypeError, match="generations"):
        list(plugin.normalize_record({**record, "generations": "trace"}, 2))
    with pytest.raises(TypeError, match="generations"):
        list(plugin.normalize_record({**record, "generations": [1]}, 3))
    with pytest.raises(TypeError, match="uuid"):
        list(plugin.normalize_record({**record, "uuid": 7}, 4))
    with pytest.raises(TypeError, match="messages"):
        list(plugin.normalize_record({"problem": "", "messages": "user"}, 5))
    with pytest.raises(TypeError, match="correctness_count"):
        list(plugin.normalize_record({**record, "correctness_count": True}, 6))


def test_opencodereasoning_filters_difficulty_and_does_not_execute_solution() -> None:
    with pytest.raises(ValueError, match="max_rows"):
        parse_ocr_settings({"difficulty": "UNKNOWN_DIFFICULTY"})
    with pytest.raises(ValueError, match="difficulty"):
        parse_ocr_settings({"max_rows": 1})
    assert parse_ocr_settings(_OCR) == _OCR
    with pytest.raises(ValueError, match="no default config"):
        parse_ocr_settings({"config": "default", "max_rows": 1, "difficulty": "EASY"})
    with pytest.raises(ValueError, match="split must match"):
        parse_ocr_settings(
            {
                "config": "split_0",
                "split": "split_1",
                "max_rows": 1,
                "difficulty": "EASY",
            }
        )
    assert (
        parse_ocr_settings(
            {
                "config": "split_1",
                "max_rows": 2,
                "difficulty": "EASY",
            }
        )["split"]
        == "split_1"
    )
    with pytest.raises(ValueError, match="unknown opencodereasoning"):
        parse_ocr_settings({**_OCR, "execute_solution": True})
    plugin = OpenCodeReasoningNormalization(parse_ocr_settings(_OCR))
    rows = _rows("opencodereasoning.jsonl")
    assert len(rows) >= 3
    first = list(plugin.normalize_record(rows[0], 0))[0]
    assert isinstance(first, TurnDraft)
    assert first.session_id == "opencodereasoning/split_0/ocr-1"
    assert first.turn_id == "opencodereasoning/split_0/ocr-1:turn-1"
    assert "tools" not in first.request
    assert first.request["messages"] == [{"role": "user", "content": "INPUT_SENTINEL_ONE"}]
    assert first.recorded_response == {
        "role": "assistant",
        "content": "OUTPUT_SENTINEL_DO_NOT_SEND",
    }
    blob = json.dumps(first.request)
    meta = json.dumps(first.metadata)
    assert "OUTPUT_SENTINEL_DO_NOT_SEND" not in blob
    assert "SOLUTION_CODE_SENTINEL_DO_NOT_EXEC" not in blob
    assert "SOLUTION_CODE_SENTINEL_DO_NOT_EXEC" not in meta
    assert first.metadata["solution_present"] is True
    assert first.metadata["license"] == "cc-by-4.0"
    assert first.metadata["source_license"] == "cc-by-4.0"
    assert first.metadata["source"] == "codechef"
    assert first.metadata["source_dataset"] == "code_contests"
    assert first.metadata["source_split"] == "train"
    assert first.metadata["difficulty"] == "UNKNOWN_DIFFICULTY"
    assert "solution_present" not in list(plugin.normalize_record(rows[1], 1))[0].metadata
    third = list(plugin.normalize_record(rows[2], 2))[0]
    assert "print(1)" not in json.dumps(third.request)
    assert "print(1)" not in json.dumps(third.metadata)
    indexed = list(plugin.normalize_record({**rows[2], "index": "7"}, 2))[0]
    assert indexed.metadata["index"] == "7"
    other = {**rows[0], "difficulty": "EASY"}
    assert list(plugin.normalize_record(other, 3)) == []
    split_1 = OpenCodeReasoningNormalization(
        parse_ocr_settings(
            {
                "config": "split_1",
                "max_rows": 1,
                "difficulty": "UNKNOWN_DIFFICULTY",
            }
        )
    )
    assert list(split_1.normalize_record(rows[0], 0))[0].session_id == (
        "opencodereasoning/split_1/ocr-1"
    )
    capped = OpenCodeReasoningNormalization(parse_ocr_settings({**_OCR, "max_rows": 1}))
    assert list(capped.normalize_record(rows[1], 1)) == []


def test_opencodereasoning_rejects_bad_rows_without_running_solution() -> None:
    plugin = OpenCodeReasoningNormalization(parse_ocr_settings(_OCR))
    record = _rows("opencodereasoning.jsonl")[0]
    with pytest.raises(ValueError, match="input"):
        list(plugin.normalize_record({**record, "input": ""}, 0))
    with pytest.raises(ValueError, match="output"):
        list(plugin.normalize_record({**record, "output": ""}, 1))
    with pytest.raises(ValueError, match="id"):
        list(plugin.normalize_record({**record, "id": ""}, 2))
    with pytest.raises(TypeError, match="solution"):
        list(plugin.normalize_record({**record, "solution": ["print(1)"]}, 3))
    with pytest.raises(TypeError, match="index"):
        list(plugin.normalize_record({**record, "index": 7}, 4))


def test_opencode_instruct_filters_domain_and_does_not_execute_unit_tests() -> None:
    with pytest.raises(ValueError, match="max_rows"):
        parse_oci_settings({"domain": "generic"})
    with pytest.raises(ValueError, match="domain"):
        parse_oci_settings({"max_rows": 1})
    assert parse_oci_settings(_OCI) == _OCI
    with pytest.raises(ValueError, match="no default config"):
        parse_oci_settings({"config": "default", "max_rows": 1, "domain": "generic"})
    with pytest.raises(ValueError, match="split"):
        parse_oci_settings({"split": "test", "max_rows": 1, "domain": "generic"})
    with pytest.raises(ValueError, match="unknown opencode_instruct"):
        parse_oci_settings({**_OCI, "execute_tests": True})
    plugin = OpenCodeInstructNormalization(parse_oci_settings(_OCI))
    rows = _rows("opencode_instruct.jsonl")
    assert len(rows) >= 3
    first = list(plugin.normalize_record(rows[0], 0))[0]
    assert isinstance(first, TurnDraft)
    assert first.session_id == "opencode_instruct/train/oci-1"
    assert first.turn_id == "opencode_instruct/train/oci-1:turn-1"
    assert "tools" not in first.request
    assert first.request["messages"] == [{"role": "user", "content": "INPUT_SENTINEL_ONE"}]
    assert first.recorded_response == {
        "role": "assistant",
        "content": "OUTPUT_CODE_SENTINEL_DO_NOT_SEND",
    }
    blob = json.dumps(first.request)
    meta = json.dumps(first.metadata)
    assert "OUTPUT_CODE_SENTINEL_DO_NOT_SEND" not in blob
    assert "UNIT_TEST_SENTINEL_DO_NOT_RUN" not in blob
    assert "UNIT_TEST_SENTINEL_DO_NOT_RUN" not in meta
    assert "JUDGEMENT_SENTINEL_DO_NOT_KEEP" not in blob
    assert "JUDGEMENT_SENTINEL_DO_NOT_KEEP" not in meta
    assert first.metadata["unit_tests_present"] is True
    assert first.metadata["tests_execution_status_present"] is True
    assert first.metadata["llm_judgement_present"] is True
    assert first.metadata["generation_algorithm"] == "self-instruct"
    assert first.metadata["average_test_score"] == "0.9"
    assert first.metadata["domain"] == "generic"
    assert first.metadata["license"] == "cc-by-4.0"
    second = list(plugin.normalize_record(rows[1], 1))[0]
    assert "UNIT_TEST_LIST_SENTINEL_DO_NOT_RUN" not in json.dumps(second.request)
    assert "UNIT_TEST_LIST_SENTINEL_DO_NOT_RUN" not in json.dumps(second.metadata)
    assert second.metadata["unit_tests_present"] is True
    third = list(plugin.normalize_record(rows[2], 2))[0]
    assert "unit_tests_present" not in third.metadata
    assert "llm_judgement_present" not in third.metadata
    decoded = {
        **rows[0],
        "unit_tests": ["assert UNIT_TEST_LIST_SENTINEL_DO_NOT_RUN == 1"],
        "tests_execution_status": ["pass", "fail"],
    }
    listed = list(plugin.normalize_record(decoded, 0))[0]
    assert listed.metadata["unit_tests_present"] is True
    assert "UNIT_TEST_LIST_SENTINEL_DO_NOT_RUN" not in json.dumps(listed.request)
    assert "UNIT_TEST_LIST_SENTINEL_DO_NOT_RUN" not in json.dumps(listed.metadata)
    assert list(plugin.normalize_record({**rows[0], "domain": "algorithm"}, 4)) == []
    capped = OpenCodeInstructNormalization(parse_oci_settings({**_OCI, "max_rows": 1}))
    assert list(capped.normalize_record(rows[1], 1)) == []


def test_opencode_instruct_rejects_bad_rows_without_running_tests() -> None:
    plugin = OpenCodeInstructNormalization(parse_oci_settings(_OCI))
    record = _rows("opencode_instruct.jsonl")[0]
    with pytest.raises(ValueError, match="input"):
        list(plugin.normalize_record({**record, "input": ""}, 0))
    with pytest.raises(ValueError, match="output"):
        list(plugin.normalize_record({**record, "output": 1}, 1))
    with pytest.raises(ValueError, match="domain"):
        list(plugin.normalize_record({**record, "domain": ""}, 2))
    with pytest.raises(ValueError, match="id"):
        list(plugin.normalize_record({**record, "id": ""}, 3))
    with pytest.raises(TypeError, match="unit_tests"):
        list(plugin.normalize_record({**record, "unit_tests": 1}, 4))
    with pytest.raises(TypeError, match="average_test_score"):
        list(plugin.normalize_record({**record, "average_test_score": 0.9}, 5))


async def _payload(ctx, row, name="request"):
    ctx.payloads.seal()
    ref = PayloadRef(row[f"{name}_payload_offset"], row[f"{name}_payload_bytes"])
    return json.loads(bytes(ctx.payloads.view(ref)))


@pytest.mark.parametrize(
    ("name", "filename", "parser", "plugin_type", "settings"),
    [
        (
            "openthoughts",
            "openthoughts.jsonl",
            parse_openthoughts_settings,
            OpenThoughtsNormalization,
            _OPEN_THOUGHTS,
        ),
        (
            "openr1_math",
            "openr1_math.jsonl",
            parse_openr1_settings,
            OpenR1MathNormalization,
            _OPENR1,
        ),
        (
            "opencodereasoning",
            "opencodereasoning.jsonl",
            parse_ocr_settings,
            OpenCodeReasoningNormalization,
            _OCR,
        ),
        (
            "opencode_instruct",
            "opencode_instruct.jsonl",
            parse_oci_settings,
            OpenCodeInstructNormalization,
            _OCI,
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
    if name == "openthoughts":
        assert payload["messages"][0]["content"] == "SYSTEM_SENTINEL"
        assert payload["messages"][1]["content"] == "USER_SENTINEL_ONE"
        assert "ASSISTANT_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        assert "TEST_CASE_SENTINEL_DO_NOT_RUN" not in json.dumps(payload)
        assert rows[0]["session_id"] == "openthoughts/train/0"
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert recorded == {"role": "assistant", "content": "ASSISTANT_SENTINEL_DO_NOT_SEND"}
    elif name == "openr1_math":
        assert payload["messages"] == [{"role": "user", "content": "PROBLEM_SENTINEL"}]
        assert "GENERATION_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        assert "LATER_GENERATION_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        assert "SOLUTION_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert recorded == {"role": "assistant", "content": "GENERATION_SENTINEL_DO_NOT_SEND"}
        assert rows[0]["session_id"] == "openr1_math/train/uuid-sentinel-1"
    elif name == "opencodereasoning":
        assert payload["messages"] == [{"role": "user", "content": "INPUT_SENTINEL_ONE"}]
        assert "SOLUTION_CODE_SENTINEL_DO_NOT_EXEC" not in json.dumps(payload)
        assert "OUTPUT_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert recorded == {"role": "assistant", "content": "OUTPUT_SENTINEL_DO_NOT_SEND"}
        assert "SOLUTION_CODE_SENTINEL_DO_NOT_EXEC" not in rows[0]["metadata_json"]
        assert rows[0]["session_id"] == "opencodereasoning/split_0/ocr-1"
    else:
        assert payload["messages"] == [{"role": "user", "content": "INPUT_SENTINEL_ONE"}]
        assert "UNIT_TEST_SENTINEL_DO_NOT_RUN" not in json.dumps(payload)
        assert "OUTPUT_CODE_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        assert "JUDGEMENT_SENTINEL_DO_NOT_KEEP" not in json.dumps(payload)
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert recorded == {"role": "assistant", "content": "OUTPUT_CODE_SENTINEL_DO_NOT_SEND"}
        assert "UNIT_TEST_SENTINEL_DO_NOT_RUN" not in rows[0]["metadata_json"]
        assert rows[0]["session_id"] == "opencode_instruct/train/oci-1"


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
        assert spec["repo"].startswith(("open-thoughts/", "open-r1/", "nvidia/"))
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
    raw = os.environ.get("PERF_BENCHMARK_DIG_2026_11_08_MAX_ROWS", "8")
    max_rows = int(raw)
    download_archive(root, max_rows=max_rows)
    _normalize_archive(root)
