from __future__ import annotations

from pathlib import Path

import pytest

from perf_benchmark.config import DatasetConfig
from perf_benchmark.datasets.mapped import DATASET_RECIPES, MappedDatasetNormalizer
from perf_benchmark.datasets.readers import (
    DatasetReadError,
    JsonObjectArrayReader,
    JsonObjectReader,
    RawRecord,
)


class CharacterCounter:
    name = "characters"
    version = "1"

    def count(self, text: str) -> int:
        return len(text)


def test_json_object_reader_streams_key_value_records(tmp_path: Path) -> None:
    source = tmp_path / "prompts.json"
    source.write_text('{"alert-a":"first","alert-b":"second"}', encoding="utf-8")

    records = list(JsonObjectReader().read(source))

    assert [record.value for record in records] == [
        {"key": "alert-a", "value": "first"},
        {"key": "alert-b", "value": "second"},
    ]
    assert [record.source_ref for record in records] == [
        f'{source}:$["alert-a"]',
        f'{source}:$["alert-b"]',
    ]


def test_json_object_array_reader_streams_each_bucket_item(tmp_path: Path) -> None:
    source = tmp_path / "filtered.json"
    source.write_text(
        '{"64":["first","second"],"128":["third"]}', encoding="utf-8"
    )

    records = list(JsonObjectArrayReader().read(source))

    assert [record.value for record in records] == [
        {"key": "64", "value": "first"},
        {"key": "64", "value": "second"},
        {"key": "128", "value": "third"},
    ]
    assert records[-1].source_ref == f'{source}:$["128"][0]'


def test_object_array_reader_yields_before_parsing_invalid_tail(tmp_path: Path) -> None:
    source = tmp_path / "broken-tail.json"
    source.write_text('{"64":["first"],"128":[not-json', encoding="utf-8")
    records = iter(JsonObjectArrayReader().read(source))

    assert next(records).value == {"key": "64", "value": "first"}
    with pytest.raises(DatasetReadError):
        list(records)


def test_jsonkv_recipe_uses_object_key_as_stable_request_id() -> None:
    normalized = MappedDatasetNormalizer(
        DATASET_RECIPES["jsonkv"], token_counter=CharacterCounter()
    ).normalize(
        RawRecord(
            {"key": "alert-42", "value": "Investigate this alert"},
            "fixture:jsonkv",
        )
    )

    assert normalized.source_request_id == "alert-42"
    assert normalized.input.messages[0].content == "Investigate this alert"
    assert normalized.expected_input_tokens == len("Investigate this alert")


def test_filtered_recipe_preserves_bucket_length_without_tokenizer() -> None:
    normalized = MappedDatasetNormalizer(DATASET_RECIPES["filtered"]).normalize(
        RawRecord({"key": "128", "value": "bucket prompt"}, "fixture:filtered")
    )

    assert normalized.input.messages[0].content == "bucket prompt"
    assert normalized.expected_input_tokens == 128
    assert normalized.expected_output_tokens is None


@pytest.mark.parametrize(
    ("format", "recipe"),
    [("json-object", "jsonkv"), ("json-object-arrays", "filtered")],
)
def test_dataset_config_exposes_object_stream_formats(
    tmp_path: Path, format: str, recipe: str
) -> None:
    config = DatasetConfig(
        path=tmp_path / "source.json",
        format=format,
        adapter="mapped-chat",
        recipe=recipe,
        work_dir=tmp_path / "work",
    )

    assert (config.format, config.recipe) == (format, recipe)
