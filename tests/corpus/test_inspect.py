import json

import pytest
import yaml

from perf_benchmark.corpus.inspect import inspect


@pytest.mark.asyncio
async def test_inspect_reports_schema_without_source_content(tmp_path):
    source = tmp_path / "data.jsonl"
    source.write_text(json.dumps({"session_id": "private-session", "prompt": "private prompt",
                                  "created_time": 1234, "output_tokens": 32}) + "\n")
    config = tmp_path / "inspect.yaml"
    config.write_text(yaml.safe_dump({"loader": {"plugin": "hf-datasets", "settings": {
        "dataset": "json", "split": "train", "data_files": "data.jsonl"}}}))
    result = await inspect(config)
    assert result["sample_rows"] == 1
    assert result["candidate_columns"]["message"] == ["prompt"]
    assert result["time_unit_requires_confirmation"] == ["created_time"]
    assert "private prompt" not in json.dumps(result)


@pytest.mark.asyncio
async def test_inspect_audits_normalized_and_selected_turns(tmp_path, tokenizer_path):
    source = tmp_path / "openqa.jsonl"
    source.write_text("\n".join(json.dumps({"id": str(index), "question": "hello",
        "chatgpt_answers": ["world"]}) for index in range(3)) + "\n")
    config = tmp_path / "inspect.yaml"
    config.write_text(yaml.safe_dump({"pipeline": {
        "loader": {"plugin": "hf-datasets", "settings": {"dataset": "json", "split": "train",
            "data_files": "openqa.jsonl"}},
        "normalization": {"plugin": "openqa", "settings": {"tokenizer_path": str(tokenizer_path)}},
        "selector": {"plugin": "all", "settings": {}}}}))
    audit = (await inspect(config))["preparation_audit"]
    assert audit["source_rows"] == 3
    assert audit["candidate_sessions"] == audit["selected_sessions"] == 3
    assert audit["before"]["turns"] == audit["after"]["turns"] == 3
