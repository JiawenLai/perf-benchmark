from __future__ import annotations

import json
from pathlib import Path

from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    FixedConcurrencyConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.cli.commands.dataset_tools import (
    convert_longbench,
    convert_zhuge_to_loogle,
    desensitize,
    export_openai_messages,
    match_system_prompts,
    profile_system_prompts,
    resample_xlsx,
)


def test_normalize_streams_mapped_dataset_to_openai_messages(tmp_path: Path, write_jsonl) -> None:
    source = write_jsonl(
        "source.jsonl",
        [
            {"question": "First?", "chatgpt_answers": ["One"]},
            {"question": "Second?", "human_answers": ["Two"]},
        ],
    )
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m"),
        dataset=DatasetConfig(
            path=source,
            reader={"kind": "jsonl"},
            adapter={"kind": "openqa"},
            work_dir=tmp_path / "work",
        ),
        workload=FixedConcurrencyConfig(concurrency=1),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )
    output = tmp_path / "normalized.jsonl"

    assert export_openai_messages(config, output) == 2

    records = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
    assert [record["messages"][0]["content"] for record in records] == ["First?", "Second?"]
    assert not tuple((tmp_path / "work").glob("prepared-*.db"))


def test_normalize_repairs_tools_and_assigns_bounded_stable_token_names(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "tools.jsonl",
        [
            {
                "id": str(index),
                "messages": [{"role": "user", "content": "same task"}],
                "tools": [{"type": "function", "function": {"name": "lookup"}}],
            }
            for index in range(2)
        ],
    )
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m"),
        dataset=DatasetConfig(path=source, adapter={"kind": "openai-messages"}, work_dir=tmp_path / "work"),
        workload=FixedConcurrencyConfig(concurrency=1),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )
    output = tmp_path / "normalized.jsonl"

    export_openai_messages(config, output, assign_token_name=True, limit=2)

    records = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
    assert len({record["token_name"] for record in records}) == 1
    assert records[0]["tools"][0]["function"]["parameters"] == {
        "type": "object",
        "properties": {},
    }


def test_desensitize_preserves_structure_and_replaces_sensitive_values() -> None:
    text = "Contact me@example.com at 13812345678; see https://github.com/o/r/x and /srv/a/b."

    assert desensitize(text) == "Contact <EMAIL> at <PHONE>; see <REPO_URL> and <FILE_PATH>."


def test_longbench_conversion_is_streamed_and_filters_character_bounds(tmp_path: Path) -> None:
    source = tmp_path / "longbench"
    source.mkdir()
    (source / "task.jsonl").write_text(
        '{"context":"abcd","question":"one"}\n{"context":"x","question":"two"}\n',
        encoding="utf-8",
    )
    templates = tmp_path / "templates.json"
    templates.write_text('{"task":"{context}: {question}"}', encoding="utf-8")
    output = tmp_path / "longbench.jsonl"

    assert convert_longbench(source, templates, output, 8, 20) == 1
    assert json.loads(output.read_text(encoding="utf-8"))["question"] == "abcd: one"


def test_zhuge_conversion_merges_and_externalizes_deduplication(tmp_path: Path) -> None:
    source = tmp_path / "zhuge"
    source.mkdir()
    payload = {
        "original_prompt": [
            {"role": "system", "content": "document"},
            {"role": "user", "content": "question"},
            {"role": "assistant", "content": "answer"},
        ]
    }
    for name in ("one.json", "two.json"):
        (source / name).write_text(json.dumps(payload), encoding="utf-8")
    output = tmp_path / "loogle.jsonl"

    assert convert_zhuge_to_loogle(source, output, deduplicate=True) == 1
    assert json.loads(output.read_text(encoding="utf-8"))["input"] == "document"
    assert not tuple(tmp_path.glob(".dedupe-*.db"))


def test_system_prompt_profile_and_matching_are_stable_per_token(tmp_path: Path) -> None:
    reference, target = tmp_path / "reference", tmp_path / "target"
    reference.mkdir()
    target.mkdir()
    reference_record = {
        "token_name": "reference-user",
        "messages": [
            {
                "role": "system",
                "content": [
                    {
                        "type": "text",
                        "text": "x-anthropic-billing-header: cc_version=1.2; cc_entrypoint=cli;",
                    },
                    {"type": "text", "text": "You are Claude Code"},
                    {"type": "text", "text": "Contact owner@example.com for QA"},
                ],
            }
        ],
    }
    target_record = {
        "token_name": "target-user",
        "messages": [
            {
                "role": "system",
                "content": [
                    {
                        "type": "text",
                        "text": "x-anthropic-billing-header: cc_version=old; cc_entrypoint=sdk;",
                    }
                ],
            }
        ],
    }
    (reference / "one.json").write_text(json.dumps(reference_record), encoding="utf-8")
    for name in ("one.json", "two.json"):
        (target / name).write_text(json.dumps(target_record), encoding="utf-8")
    report = tmp_path / "profile.md"

    profile_system_prompts(reference, target, report)
    distribution = tmp_path / "profile_distribution.json"
    matched = tmp_path / "matched"
    assert match_system_prompts(target, matched, distribution, seed=7) == 2

    outputs = [
        json.loads(path.read_text(encoding="utf-8")) for path in sorted(matched.glob("*.json"))
    ]
    assert all("cc_version=1.2" in item["messages"][0]["content"][0]["text"] for item in outputs)
    assert all(
        item["messages"][0]["content"][-1]["text"] == "Contact <EMAIL> for QA" for item in outputs
    )
    assert not tuple(tmp_path.glob(".system-profile-*.db"))


def test_xlsx_resampling_uses_external_rows_and_updates_summary(tmp_path: Path) -> None:
    import openpyxl

    source = tmp_path / "source.xlsx"
    workbook = openpyxl.Workbook()
    summary = workbook.active
    summary.title = "统计摘要"
    summary.append(["name", "count"])
    summary.append(["requests", 2])
    detail = workbook.create_sheet("详细数据")
    detail.append(["序号", "TTFT", "消息内容"])
    detail.append([1, 10.0, "one"])
    detail.append([2, 20.0, "two"])
    workbook.save(source)
    output = tmp_path / "resampled.xlsx"

    assert resample_xlsx(source, output, "详细数据", 5, 42, 0.1) == 3

    result = openpyxl.load_workbook(output, read_only=True, data_only=True)
    assert result["统计摘要"]["B2"].value == 5
    assert sum(1 for _ in result["详细数据"].iter_rows(values_only=True)) == 6
    result.close()
    assert not tuple(tmp_path.glob(".xlsx-rows-*.db"))
