from __future__ import annotations

import json

from perf_benchmark.core.errors import ProfilePreparationError
from perf_benchmark.tui.errors import format_tui_error, suggest_profile_from_source


def test_suggest_profile_from_openqa_jsonl(tmp_path) -> None:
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
    assert suggest_profile_from_source(str(source)) == "openqa"


def test_format_tui_error_guides_openqa_mismatch(tmp_path) -> None:
    source = tmp_path / "open_qa.jsonl"
    source.write_text(
        json.dumps({"question": "q", "chatgpt_answers": ["c"]}) + "\n",
        encoding="utf-8",
    )
    error = ProfilePreparationError(
        "openai-messages@2",
        ValueError(f"{source}:row-1: id must be non-empty text"),
        code="profile_normalization_failed",
        stage="profile_normalization",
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
