from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from perf_benchmark.datasets.preparation.loaders import (
    LoaderCatalog,
    LoaderError,
    LoaderErrorKind,
    PhysicalRecord,
    built_in_loader_definitions,
)


def test_local_json_loader_definition_reads_json_and_jsonl_in_source_order(tmp_path):
    jsonl = tmp_path / "rows.jsonl"
    jsonl.write_text(
        json.dumps({"id": "first", "messages": []})
        + "\n"
        + json.dumps({"id": "second", "messages": []})
        + "\n",
        encoding="utf-8",
    )
    definition = next(item for item in built_in_loader_definitions() if item.name == "local-json")

    loader = definition.create({"batch_rows": 1})
    batches = list(loader.load(jsonl))

    assert [record for batch in batches for record in batch.records] == [
        PhysicalRecord(f"{jsonl}:1", 0, {"id": "first", "messages": []}),
        PhysicalRecord(f"{jsonl}:2", 1, {"id": "second", "messages": []}),
    ]
    assert definition.capabilities.formats == ("json", "jsonl")
    assert definition.capabilities.emits_canonical_records is False


def test_loader_catalog_discovers_external_definitions_without_private_registry(monkeypatch):
    external = SimpleNamespace(
        name="external-test",
        load=lambda: replace(
            next(item for item in built_in_loader_definitions() if item.name == "local-json"),
            name="external-test",
        ),
    )
    monkeypatch.setattr(
        "perf_benchmark.datasets.preparation.loaders.entry_points",
        lambda: {"perf_benchmark.dataset_loaders": (external,)},
    )

    catalog = LoaderCatalog.discover()

    assert catalog.resolve("external-test").name == "external-test"


def test_recognized_local_read_failure_is_terminal(tmp_path):
    source = tmp_path / "broken.jsonl"
    source.write_text('{"id": "ok"}\nnot-json\n', encoding="utf-8")
    definition = next(item for item in built_in_loader_definitions() if item.name == "local-json")

    with pytest.raises(LoaderError) as error:
        list(definition.create({}).load(source))

    assert error.value.kind is LoaderErrorKind.TERMINAL


def test_json_array_streams_without_whole_file_read(monkeypatch, tmp_path):
    source = tmp_path / "rows.json"
    source.write_text(json.dumps([{"id": "first"}, {"id": "second"}]), encoding="utf-8")
    definition = next(item for item in built_in_loader_definitions() if item.name == "local-json")
    monkeypatch.setattr(
        "perf_benchmark.datasets.preparation.loaders.Path.read_text",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("whole-file read")),
    )

    records = [
        record
        for batch in definition.create({"batch_rows": 1}).load(source)
        for record in batch.records
    ]

    assert [record.value for record in records] == [{"id": "first"}, {"id": "second"}]


def test_loader_rejects_one_record_larger_than_its_byte_bound(tmp_path):
    source = tmp_path / "rows.jsonl"
    source.write_text(json.dumps({"value": "x" * 100}) + "\n", encoding="utf-8")
    definition = next(item for item in built_in_loader_definitions() if item.name == "local-json")

    with pytest.raises(LoaderError, match="exceeds loader batch_bytes"):
        list(definition.create({"batch_bytes": 32}).load(source))
