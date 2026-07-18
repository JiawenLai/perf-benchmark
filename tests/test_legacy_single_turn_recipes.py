from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.config import DatasetConfig
from perf_benchmark.core.models import ChatInput
from perf_benchmark.datasets.mapped import DATASET_RECIPES, MappedDatasetNormalizer
from perf_benchmark.datasets.readers import RawRecord


class CharacterCounter:
    name = "characters"
    version = "1"

    def count(self, text: str) -> int:
        return len(text)


@pytest.mark.parametrize(
    ("recipe", "row", "expected_prompt", "expected_output_tokens"),
    [
        (
            "longbench_v1",
            {"id": "long-1", "question": "A complete LongBench prompt"},
            "A complete LongBench prompt",
            None,
        ),
        (
            "mediway",
            {"id": "medical-1", "消息内容": "Generate a case", "Completion": 96},
            "Generate a case",
            96,
        ),
        (
            "sale-agent",
            {"id": "sale-1", "消息内容": "Qualify this lead", "Completion": "48"},
            "Qualify this lead",
            48,
        ),
        (
            "sznsh",
            {"id": "support-1", "消息内容": "Answer the customer", "Completion": 32},
            "Answer the customer",
            32,
        ),
    ],
)
def test_text_and_spreadsheet_recipes_share_mapping_contract(
    recipe: str,
    row: dict,
    expected_prompt: str,
    expected_output_tokens: int | None,
) -> None:
    normalized = MappedDatasetNormalizer(
        DATASET_RECIPES[recipe], token_counter=CharacterCounter()
    ).normalize(RawRecord(row, f"fixture:{recipe}"))

    assert isinstance(normalized.input, ChatInput)
    assert normalized.input.messages[0].content == expected_prompt
    assert normalized.expected_input_tokens == len(expected_prompt)
    assert normalized.expected_output_tokens == expected_output_tokens
    assert normalized.metadata["recipe"] == recipe


def test_code_review_recipe_reads_nested_json_and_recorded_usage() -> None:
    row = {
        "id": "review-1",
        "process_data": json.dumps(
            {
                "prompts": [
                    {"role": "user", "text": "Review this patch", "files": []}
                ]
            }
        ),
        "outputs": json.dumps(
            {
                "text": "No blocking issues",
                "usage": {"prompt_tokens": 17, "completion_tokens": 4},
            }
        ),
    }

    normalized = MappedDatasetNormalizer(
        DATASET_RECIPES["code-review"], token_counter=CharacterCounter()
    ).normalize(RawRecord(row, "fixture:code-review"))

    assert normalized.input.messages[0].content == "Review this patch"
    assert normalized.expected_input_tokens == 17
    assert normalized.expected_output_tokens == 4


@pytest.mark.parametrize(
    "recipe",
    ["code-review", "longbench_v1", "mediway", "sale-agent", "sznsh"],
)
def test_dataset_config_exposes_legacy_single_turn_recipe(
    tmp_path: Path, recipe: str
) -> None:
    config = DatasetConfig(
        path=tmp_path / "source.jsonl",
        work_dir=tmp_path / "work",
        adapter="mapped-chat",
        recipe=recipe,
    )

    assert config.recipe == recipe
