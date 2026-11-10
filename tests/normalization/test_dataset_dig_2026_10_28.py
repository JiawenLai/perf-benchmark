from __future__ import annotations

import hashlib
import json
import os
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
from perf_benchmark.plugins.normalization.aimo_validation_aime import (
    AIMOValidationAIMENormalization,
    parse_settings as parse_aimo_settings,
)
from perf_benchmark.plugins.normalization.aya import (
    AyaNormalization,
    parse_settings as parse_aya_settings,
)
from perf_benchmark.plugins.normalization.codeforces import (
    CodeforcesNormalization,
    parse_settings as parse_codeforces_settings,
)

ROOT = Path(__file__).resolve().parents[2]
_PLUGINS = ("aimo_validation_aime", "codeforces", "aya")
_AIMO = {"split": "train"}
_CODEFORCES = {"config": "default", "split": "test", "max_description_chars": 8000}
_AYA = {"config": "default", "split": "test", "language_code": "zho"}
_ARCHIVE = "/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets"


def _rows(name: str) -> list[dict]:
    path = ROOT / "examples" / "data" / name
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _source(plugin: str) -> str:
    return (ROOT / "perf_benchmark/plugins/normalization" / plugin / "__init__.py").read_text()


def test_catalog_resolves_dig_p0_plugins() -> None:
    registry = create_registry()
    names = registry.names("normalization")
    # Tip 30cef406 registry.names("normalization") is 45. The lock's 43 is that
    # list without the non-dataset normalizers embedding and rerank.
    assert len(names) == 57
    assert len([name for name in names if name not in {"embedding", "rerank"}]) == 55
    for name in _PLUGINS:
        spec = registry.resolve("normalization", name)
        assert spec.stage == "normalization"
        assert spec.name == name
        assert name in names
    for name in ("frames", "longwriter", "helpsteer3", "cruxeval"):
        assert name in names


def test_example_configs_bind_dig_p0_plugins() -> None:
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
        "https://huggingface.co/datasets/AI-MO/aimo-validation-aime",
        "https://huggingface.co/datasets/open-r1/codeforces",
        "https://huggingface.co/datasets/CohereForAI/aya_dataset",
    ):
        assert source in catalog
    assert _ARCHIVE in catalog
    assert _ARCHIVE in archive
    assert "不是 CLEAR 的唯一语料" in catalog
    aimo = catalog.split("## `aimo_validation_aime`", 1)[1].split("## `codeforces`", 1)[0]
    assert "Apache-2.0" in aimo
    assert "math_500" in aimo
    assert "numinamath_cot" in aimo
    assert "aimo_validation_aime/train/{id}" in aimo
    assert "answer" in aimo and "solution" in aimo
    codeforces = catalog.split("## `codeforces`", 1)[1].split("## `aya`", 1)[0]
    assert "不跑 official_tests" in codeforces
    assert "CC-BY-4.0" in codeforces
    assert "https://creativecommons.org/licenses/by/4.0/" in codeforces
    for other in ("livecodebench", "mbpp", "bigcodebench", "ds1000", "cruxeval"):
        assert other in codeforces
    assert "max_description_chars" in codeforces
    aya = catalog.split("## `aya`", 1)[1]
    assert "demographics" in aya
    assert "global_mmlu" in aya
    assert "belebele" in aya
    assert "language_code" in aya
    assert "zho" in aya


def test_aimo_records_answer_and_solution_only() -> None:
    assert parse_aimo_settings({}) == {"split": "train", "max_rows": None}
    assert parse_aimo_settings({"max_rows": 2})["max_rows"] == 2
    with pytest.raises(ValueError, match="split"):
        parse_aimo_settings({"split": "test"})
    with pytest.raises(ValueError, match="max_rows"):
        parse_aimo_settings({"max_rows": 0})
    with pytest.raises(ValueError, match="unknown aimo_validation_aime"):
        parse_aimo_settings({"solve": True})
    source = _source("aimo_validation_aime")
    assert "exec(" not in source
    assert "eval(" not in source
    assert "load_dataset" not in source
    plugin = AIMOValidationAIMENormalization(parse_aimo_settings(_AIMO))
    rows = _rows("aimo_validation_aime.jsonl")
    assert len(rows) >= 3
    drafts = [list(plugin.normalize_record(record, index))[0] for index, record in enumerate(rows)]
    assert all(isinstance(draft, TurnDraft) for draft in drafts)
    first = drafts[0]
    assert first.session_id == "aimo_validation_aime/train/0"
    assert first.turn_id == "aimo_validation_aime/train/0:turn-1"
    assert first.turn_order_key == 0
    assert "tools" not in first.request
    assert first.request["messages"] == [{
        "role": "user",
        "content": rows[0]["problem"],
    }]
    assert first.recorded_response == {
        "role": "assistant",
        "content": "SOLUTION_SENTINEL_DO_NOT_SEND\n\nAnswer: 42",
    }
    blob = json.dumps(first.request)
    assert "SOLUTION_SENTINEL_DO_NOT_SEND" not in blob
    assert "42" not in blob
    assert "answer" not in first.metadata
    assert "solution" not in first.metadata
    assert first.metadata["license"] == "apache-2.0"
    assert first.metadata["url"].startswith("https://artofproblemsolving.com/")
    assert drafts[1].recorded_response["content"].endswith("ANSWER_SENTINEL_DO_NOT_SEND")
    assert "ANSWER_SENTINEL_DO_NOT_SEND" not in json.dumps(drafts[1].request)
    assert "url" not in drafts[2].metadata
    unlabeled = {key: value for key, value in rows[0].items() if key != "id"}
    hashed = list(plugin.normalize_record(unlabeled, 9))[0]
    digest = hashlib.sha256(rows[0]["problem"].encode()).hexdigest()
    assert hashed.session_id == f"aimo_validation_aime/train/{digest}"
    with pytest.raises(TypeError, match="id"):
        list(plugin.normalize_record({**rows[0], "id": -1}, 10))
    with pytest.raises(TypeError, match="id"):
        list(plugin.normalize_record({**rows[0], "id": True}, 11))
    capped = AIMOValidationAIMENormalization(parse_aimo_settings({"max_rows": 1}))
    assert list(capped.normalize_record(rows[1], 1)) == []
    assert list(capped.normalize_record(rows[0], 0))[0].session_id == "aimo_validation_aime/train/0"


def test_aimo_rejects_missing_problem_answer_and_solution() -> None:
    plugin = AIMOValidationAIMENormalization(parse_aimo_settings({}))
    record = _rows("aimo_validation_aime.jsonl")[0]
    with pytest.raises(ValueError, match="problem"):
        list(plugin.normalize_record({**record, "problem": ""}, 0))
    missing = dict(record)
    del missing["answer"]
    with pytest.raises(ValueError, match="answer"):
        list(plugin.normalize_record(missing, 1))
    with pytest.raises(ValueError, match="answer"):
        list(plugin.normalize_record({**record, "answer": 42}, 2))
    with pytest.raises(ValueError, match="solution"):
        list(plugin.normalize_record({**record, "solution": ""}, 3))
    with pytest.raises(TypeError, match="url"):
        list(plugin.normalize_record({**record, "url": 1}, 4))


def test_codeforces_keeps_tests_out_of_the_request() -> None:
    with pytest.raises(ValueError, match="max_description_chars"):
        parse_codeforces_settings({})
    assert parse_codeforces_settings({"max_description_chars": 8000}) == {
        "split": "test",
        "config": "default",
        "include_io": True,
        "max_rows": None,
        "max_description_chars": 8000,
        "max_io_chars": 2000,
    }
    assert parse_codeforces_settings({
        "split": "train",
        "max_rows": 4,
        "max_description_chars": 1000,
        "include_io": False,
    })["split"] == "train"
    with pytest.raises(ValueError, match="train requires max_rows"):
        parse_codeforces_settings({"split": "train", "max_description_chars": 100})
    with pytest.raises(ValueError, match="split"):
        parse_codeforces_settings({"split": "validation", "max_description_chars": 100})
    with pytest.raises(ValueError, match="config"):
        parse_codeforces_settings({"config": "verifiable", "max_description_chars": 100})
    with pytest.raises(ValueError, match="config"):
        parse_codeforces_settings({"config": "verifiable-prompts", "max_description_chars": 100})
    with pytest.raises(ValueError, match="include_io"):
        parse_codeforces_settings({"include_io": 1, "max_description_chars": 100})
    with pytest.raises(ValueError, match="unknown codeforces"):
        parse_codeforces_settings({"max_description_chars": 100, "execute_tests": True})
    source = _source("codeforces")
    for banned in ("exec(", "eval(", "subprocess", "piston", "load_dataset", "os.system"):
        assert banned not in source
    plugin = CodeforcesNormalization(parse_codeforces_settings(_CODEFORCES))
    rows = _rows("codeforces.jsonl")
    assert len(rows) >= 3
    first = list(plugin.normalize_record(rows[0], 0))[0]
    assert isinstance(first, TurnDraft)
    assert first.session_id == "codeforces/test/1900A"
    assert first.turn_id == "codeforces/test/1900A:turn-1"
    assert first.turn_order_key == 0
    assert "tools" not in first.request
    prompt = first.request["messages"][0]["content"]
    assert prompt.startswith("Sentinel Array\n\nShort description one.")
    assert "INPUT_FORMAT_SENTINEL" in prompt
    assert "OUTPUT_FORMAT_SENTINEL" in prompt
    assert "Example 1" in prompt
    request_blob = json.dumps(first.request)
    for hidden in (
        "OFFICIAL_TEST_SENTINEL_DO_NOT_RUN",
        "CHECKER_SENTINEL_DO_NOT_EXEC",
        "EDITORIAL_SENTINEL_DO_NOT_SEND",
        "NOTE_SENTINEL_DO_NOT_SEND",
        "INTERACTION_SENTINEL_DO_NOT_SEND",
    ):
        assert hidden not in request_blob
    assert first.recorded_response == {
        "role": "assistant",
        "content": "EDITORIAL_SENTINEL_DO_NOT_SEND",
    }
    meta_blob = json.dumps(first.metadata)
    assert "OFFICIAL_TEST_SENTINEL_DO_NOT_RUN" not in meta_blob
    assert "CHECKER_SENTINEL_DO_NOT_EXEC" not in meta_blob
    assert first.metadata["official_tests_count"] == 1
    assert first.metadata["generated_tests"] == 3
    assert first.metadata["executable"] is True
    assert first.metadata["generated_checker_present"] is True
    assert first.metadata["license"] == "cc-by-4.0"
    assert first.metadata["rating"] == 800
    second = list(plugin.normalize_record(rows[1], 1))[0]
    assert second.session_id == "codeforces/test/1900B"
    assert second.recorded_response is None
    assert "generated_checker_present" not in second.metadata
    assert second.metadata["official_tests_count"] == 0
    third = list(plugin.normalize_record(rows[2], 2))[0]
    assert "THIRD_EXAMPLE_DO_NOT_SEND" not in third.request["messages"][0]["content"]
    assert "Example 1" in third.request["messages"][0]["content"]
    assert "Example 2" in third.request["messages"][0]["content"]
    statements = CodeforcesNormalization(parse_codeforces_settings({
        **_CODEFORCES,
        "include_io": False,
    }))
    bare = list(statements.normalize_record(rows[0], 0))[0]
    assert "INPUT_FORMAT_SENTINEL" not in bare.request["messages"][0]["content"]
    assert "OFFICIAL_TEST_SENTINEL_DO_NOT_RUN" not in json.dumps(bare.request)
    truncated = CodeforcesNormalization(parse_codeforces_settings({
        **_CODEFORCES,
        "max_io_chars": 5,
    }))
    short = list(truncated.normalize_record(rows[0], 0))[0].request["messages"][0]["content"]
    assert "INPUT\n[truncated]" in short
    assert "FORMAT_SENTINEL" not in short
    limited = CodeforcesNormalization(parse_codeforces_settings({
        **_CODEFORCES,
        "max_description_chars": len(rows[0]["description"]) - 1,
    }))
    assert list(limited.normalize_record(rows[0], 0)) == []
    kept = CodeforcesNormalization(parse_codeforces_settings({
        **_CODEFORCES,
        "max_description_chars": len(rows[0]["description"]),
    }))
    assert list(kept.normalize_record(rows[0], 0))[0].session_id == "codeforces/test/1900A"
    unlabeled = {key: value for key, value in rows[0].items() if key != "id"}
    hashed = list(plugin.normalize_record(unlabeled, 4))[0]
    digest = hashlib.sha256(f"{rows[0]['title']}\n{rows[0]['description']}".encode()).hexdigest()
    assert hashed.session_id == f"codeforces/test/{digest}"
    capped = CodeforcesNormalization(parse_codeforces_settings({**_CODEFORCES, "max_rows": 1}))
    assert list(capped.normalize_record(rows[1], 1)) == []
    train = CodeforcesNormalization(parse_codeforces_settings({
        "split": "train",
        "max_rows": 1,
        "max_description_chars": 8000,
    }))
    assert list(train.normalize_record(rows[0], 0))[0].session_id == "codeforces/train/1900A"


def test_codeforces_rejects_bad_statements_and_does_not_execute_tests() -> None:
    plugin = CodeforcesNormalization(parse_codeforces_settings(_CODEFORCES))
    record = _rows("codeforces.jsonl")[0]
    with pytest.raises(ValueError, match="title"):
        list(plugin.normalize_record({**record, "title": ""}, 0))
    missing = dict(record)
    del missing["description"]
    with pytest.raises(ValueError, match="description"):
        list(plugin.normalize_record(missing, 1))
    with pytest.raises(TypeError, match="input_format"):
        list(plugin.normalize_record({**record, "input_format": 1}, 2))
    with pytest.raises(TypeError, match="examples"):
        list(plugin.normalize_record({**record, "examples": "1 2"}, 3))
    with pytest.raises(TypeError, match="editorial"):
        list(plugin.normalize_record({**record, "editorial": ["walkthrough"]}, 4))
    with pytest.raises(TypeError, match="official_tests"):
        list(plugin.normalize_record({**record, "official_tests": "OFFICIAL_TEST_SENTINEL_DO_NOT_RUN"}, 5))
    with pytest.raises(TypeError, match="generated_tests"):
        list(plugin.normalize_record({
            **record,
            "generated_tests": [{"input": "DO_NOT_RUN", "output": "0"}],
        }, 6))
    with pytest.raises(TypeError, match="executable"):
        list(plugin.normalize_record({**record, "executable": "python main.py"}, 7))
    with pytest.raises(TypeError, match="generated_checker"):
        list(plugin.normalize_record({**record, "generated_checker": ["checker.py"]}, 8))
    with pytest.raises(TypeError, match="id"):
        list(plugin.normalize_record({**record, "id": 1900}, 9))


def test_aya_filters_language_and_refuses_demographics() -> None:
    assert parse_aya_settings({}) == {
        "config": "default",
        "split": "test",
        "language_code": "zho",
        "language": None,
        "max_rows": None,
    }
    assert parse_aya_settings({"language_code": "eng"})["language_code"] == "eng"
    assert parse_aya_settings({"language": "English", "language_code": "eng"})["language"] == "English"
    with pytest.raises(ValueError, match="demographics"):
        parse_aya_settings({"config": "demographics"})
    with pytest.raises(ValueError, match="config"):
        parse_aya_settings({"config": "demographics-extra"})
    with pytest.raises(ValueError, match="language_code"):
        parse_aya_settings({"language_code": "xx"})
    with pytest.raises(ValueError, match="language_code"):
        parse_aya_settings({"language_code": None})
    with pytest.raises(ValueError, match="language"):
        parse_aya_settings({"language": ""})
    with pytest.raises(ValueError, match="split"):
        parse_aya_settings({"split": "validation"})
    with pytest.raises(ValueError, match="train requires max_rows"):
        parse_aya_settings({"split": "train"})
    with pytest.raises(ValueError, match="unknown aya"):
        parse_aya_settings({"load_demographics": True})
    source = _source("aya")
    assert "exec(" not in source
    assert "eval(" not in source
    assert "load_dataset" not in source
    plugin = AyaNormalization(parse_aya_settings(_AYA))
    rows = _rows("aya.jsonl")
    assert len(rows) >= 3
    assert any(row["language_code"] != "eng" for row in rows)
    assert any(row["language"] != "English" for row in rows)
    drafts = [list(plugin.normalize_record(record, index))[0] for index, record in enumerate(rows)]
    first = drafts[0]
    assert isinstance(first, TurnDraft)
    assert first.session_id == "aya/test/zho/0"
    assert first.turn_id == "aya/test/zho/0:turn-1"
    assert first.turn_order_key == 0
    assert "tools" not in first.request
    assert first.request["messages"] == [{"role": "user", "content": rows[0]["inputs"]}]
    assert first.recorded_response == {
        "role": "assistant",
        "content": "TARGET_SENTINEL_DO_NOT_SEND",
    }
    blob = json.dumps(first.request)
    assert "TARGET_SENTINEL_DO_NOT_SEND" not in blob
    assert "USER_SENTINEL_DO_NOT_KEEP" not in blob
    assert "user_id" not in first.metadata
    assert "USER_SENTINEL_DO_NOT_KEEP" not in json.dumps(first.metadata)
    assert first.metadata["language_code"] == "zho"
    assert first.metadata["language"] == "Simplified Chinese"
    assert first.metadata["annotation_type"] == "original-annotations"
    assert first.metadata["license"] == "apache-2.0"
    assert drafts[2].session_id == "aya/test/zho/2"
    english = {
        "inputs": "Name a primary color.",
        "targets": "ENG_TARGET_DO_NOT_SEND",
        "language": "English",
        "language_code": "eng",
        "annotation_type": "original-annotations",
        "user_id": "eng-user",
    }
    assert list(plugin.normalize_record(english, 3)) == []
    english_only = AyaNormalization(parse_aya_settings({"language_code": "eng"}))
    kept = list(english_only.normalize_record(english, 3))[0]
    assert kept.session_id == "aya/test/eng/3"
    assert kept.recorded_response["content"] == "ENG_TARGET_DO_NOT_SEND"
    assert "ENG_TARGET_DO_NOT_SEND" not in json.dumps(kept.request)
    assert list(english_only.normalize_record(rows[0], 0)) == []
    named = AyaNormalization(parse_aya_settings({"language_code": "zho", "language": "Chinese"}))
    assert list(named.normalize_record(rows[0], 0)) == []
    assert list(named.normalize_record(rows[2], 2))[0].session_id == "aya/test/zho/2"
    capped = AyaNormalization(parse_aya_settings({**_AYA, "max_rows": 1}))
    assert list(capped.normalize_record(rows[1], 1)) == []
    assert list(capped.normalize_record(rows[0], 0))[0].session_id == "aya/test/zho/0"
    train = AyaNormalization(parse_aya_settings({"split": "train", "max_rows": 1}))
    assert list(train.normalize_record(rows[0], 0))[0].session_id == "aya/train/zho/0"


def test_aya_rejects_missing_fields_and_demographics_rows() -> None:
    plugin = AyaNormalization(parse_aya_settings({}))
    record = _rows("aya.jsonl")[0]
    with pytest.raises(ValueError, match="inputs"):
        list(plugin.normalize_record({**record, "inputs": ""}, 0))
    with pytest.raises(ValueError, match="targets"):
        list(plugin.normalize_record({**record, "targets": 1}, 1))
    missing = dict(record)
    del missing["targets"]
    with pytest.raises(ValueError, match="targets"):
        list(plugin.normalize_record(missing, 2))
    with pytest.raises(ValueError, match="language_code"):
        list(plugin.normalize_record({**record, "language_code": ""}, 3))
    with pytest.raises(TypeError, match="annotation_type"):
        list(plugin.normalize_record({**record, "annotation_type": 1}, 4))
    demographics = {
        "user_id": "annotator",
        "age_range": [25, 35],
        "gender": "female",
        "languages": ["English"],
        "dialects": ["Hausa"],
    }
    with pytest.raises(ValueError, match="inputs"):
        list(plugin.normalize_record(demographics, 5))


async def _payload(ctx, row, name="request"):
    ctx.payloads.seal()
    ref = PayloadRef(row[f"{name}_payload_offset"], row[f"{name}_payload_bytes"])
    return json.loads(bytes(ctx.payloads.view(ref)))


@pytest.mark.parametrize(
    ("name", "filename", "parser", "plugin_type", "settings"),
    [
        ("aimo_validation_aime", "aimo_validation_aime.jsonl", parse_aimo_settings, AIMOValidationAIMENormalization, _AIMO),
        ("codeforces", "codeforces.jsonl", parse_codeforces_settings, CodeforcesNormalization, _CODEFORCES),
        ("aya", "aya.jsonl", parse_aya_settings, AyaNormalization, _AYA),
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
    assert "tools" not in payload
    if name == "aimo_validation_aime":
        assert payload["messages"][0]["content"] == "How many integers n satisfy the sentinel equation?"
        assert "SOLUTION_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        assert rows[0]["session_id"] == "aimo_validation_aime/train/0"
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert recorded == {
            "role": "assistant",
            "content": "SOLUTION_SENTINEL_DO_NOT_SEND\n\nAnswer: 42",
        }
    elif name == "codeforces":
        assert payload["messages"][0]["content"].startswith("Sentinel Array")
        assert "OFFICIAL_TEST_SENTINEL_DO_NOT_RUN" not in json.dumps(payload)
        assert "CHECKER_SENTINEL_DO_NOT_EXEC" not in json.dumps(payload)
        assert "EDITORIAL_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert recorded == {"role": "assistant", "content": "EDITORIAL_SENTINEL_DO_NOT_SEND"}
        assert "OFFICIAL_TEST_SENTINEL_DO_NOT_RUN" not in rows[0]["metadata_json"]
        assert rows[0]["session_id"] == "codeforces/test/1900A"
    else:
        assert payload["messages"][0]["content"] == "用一句话介绍哨兵城市。"
        assert "TARGET_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        assert "USER_SENTINEL_DO_NOT_KEEP" not in json.dumps(payload)
        assert "USER_SENTINEL_DO_NOT_KEEP" not in rows[0]["metadata_json"]
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert recorded == {"role": "assistant", "content": "TARGET_SENTINEL_DO_NOT_SEND"}
        assert rows[0]["session_id"] == "aya/test/zho/0"


@pytest.mark.skipif(
    not os.environ.get("PERF_BENCHMARK_DIG_P0_ARCHIVE"),
    reason="real-download CLEAR is Mac-gated; fixtures are not the sole CLEAR corpus",
)
def test_flagged_archive_normalizes_local_rows_without_hub() -> None:
    root = Path(os.environ["PERF_BENCHMARK_DIG_P0_ARCHIVE"])
    specs = (
        ("aimo_validation_aime.jsonl", parse_aimo_settings, AIMOValidationAIMENormalization, _AIMO),
        ("codeforces.jsonl", parse_codeforces_settings, CodeforcesNormalization, _CODEFORCES),
        ("aya.jsonl", parse_aya_settings, AyaNormalization, _AYA),
    )
    for filename, parser, plugin_type, settings in specs:
        path = root / filename
        if not path.is_file():
            pytest.skip(f"missing {path}; this smoke does not call the Hub")
        plugin = plugin_type(parser(settings))
        produced = 0
        for index, line in enumerate(path.read_text().splitlines()):
            if not line.strip():
                continue
            produced += len(list(plugin.normalize_record(json.loads(line), index)))
            if produced >= 1:
                break
        assert produced >= 1
