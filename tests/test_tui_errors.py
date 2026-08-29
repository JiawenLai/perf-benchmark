from __future__ import annotations

import json

from perf_benchmark.core.errors import DatasetProviderError
from perf_benchmark.core.runtime import DrainTimeoutError
from perf_benchmark.tui.errors import format_tui_error, suggest_dataset_plugin_from_source


def test_suggest_dataset_plugin_from_openqa_jsonl(tmp_path) -> None:
    source = tmp_path / "open_qa.jsonl"
    source.write_text(
        json.dumps(
            {
                "question": "q",
                "human_answers": ["h"],
                "chatgpt_answers": ["c"],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    assert suggest_dataset_plugin_from_source(str(source)) == "openqa-dataset"


def test_format_tui_error_guides_openqa_mismatch(tmp_path) -> None:
    source = tmp_path / "open_qa.jsonl"
    source.write_text(
        json.dumps({"question": "q", "chatgpt_answers": ["c"]}) + "\n",
        encoding="utf-8",
    )
    error = DatasetProviderError(
        "openai-messages@2",
        ValueError(f"{source}:row-1: id must be non-empty text"),
        code="dataset_normalization_failed",
        stage="dataset_normalization",
    )
    text = format_tui_error(
        error,
        dataset_plugin="openai-messages-dataset",
        dataset_path=str(source),
    )
    assert "id must be non-empty text" in text
    assert "details redacted" not in text
    assert "openqa" in text
    assert "/edit" in text
    assert "openai-messages" in text


def test_format_tui_error_explains_drain_timeout() -> None:
    text = format_tui_error(DrainTimeoutError(1, 60.0))
    assert "drain timed out after 60.0s with 1 requests in flight" in text
    assert "still generating" in text
    assert "max_tokens" in text
    assert "Ollama" not in text
    assert "OLLAMA" not in text
