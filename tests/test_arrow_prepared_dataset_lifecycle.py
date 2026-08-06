from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path

from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.selection_assembly import configured_selection_assembly
from perf_benchmark.config import DatasetConfig, FixedConcurrencyConfig, SelectionConfigModel
from perf_benchmark.core.models import ChatInput, FeedPlan, MediaReference, TextPart
from perf_benchmark.datasets.pipeline.feed import SqliteWorkloadFeed
from perf_benchmark.datasets.io.readers import DatasetReadError
import pytest


def test_arrow_batch_prepared_dataset_reaches_workload_feed(tmp_path: Path) -> None:
    source = tmp_path / "requests.jsonl"
    source.write_text(
        '{"id":"request-1","messages":[{"role":"user","content":"hello"}],'
        '"metadata":{"answer":"world"}}\n',
        encoding="utf-8",
    )
    dataset = DatasetConfig(
        path=source,
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "prepared",
        ingest_batch_rows=2,
        ingest_batch_bytes=4096,
    )

    with PreparedDatasetScope.acquire(
        dataset,
        FixedConcurrencyConfig(concurrency=1),
    ) as prepared:
        assert prepared.manifest.diagnostics.data_plane == "arrow-record-batch"
        selection = configured_selection_assembly(
            tmp_path / "selections", SelectionConfigModel()
        ).apply(prepared, run_id="arrow-tracer")
        units = asyncio.run(_consume(selection))

    assert [unit.unit_id for unit in units] == ["request-1"]
    request = units[0].request
    assert isinstance(request.input, ChatInput)
    assert request.input.messages[0].content == "hello"
    assert request.metadata["source_ref"].endswith("requests.jsonl:1")


async def _consume(selection):
    feed = SqliteWorkloadFeed(selection, FeedPlan(max_units=2, max_bytes=4096))
    try:
        return await feed.fetch_units_async()
    finally:
        await feed.close()


def test_recursive_json_directory_preserves_mixed_message_content(tmp_path: Path) -> None:
    source = tmp_path / "snapshot"
    shard = source / "main" / "train"
    shard.mkdir(parents=True)
    rows = (
        {
            "id": "text-content",
            "messages": [{"role": "user", "content": "hello"}],
        },
        {
            "id": "part-content",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "look"},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": "data:image/png;base64,"
                            + base64.b64encode(
                                b"\x89PNG\r\n\x1a\n" + b"prepared-image"
                            ).decode()
                        },
                    },
                    ],
                }
            ],
        },
    )
    for index, row in enumerate(rows):
        (shard / f"{index}.json").write_text(json.dumps(row), encoding="utf-8")

    dataset = DatasetConfig(
        path=source,
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "prepared",
        ingest_batch_rows=2,
        ingest_batch_bytes=4096,
    )
    with PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        assert prepared.manifest.raw_count == 2
        assert prepared.manifest.diagnostics.data_plane == "arrow-record-batch"
        selection = configured_selection_assembly(
            tmp_path / "selections", SelectionConfigModel()
        ).apply(prepared, run_id="recursive")
        units = asyncio.run(_consume(selection))

    by_id = {unit.unit_id: unit.request.input.messages[0].content for unit in units}
    assert by_id["text-content"] == "hello"
    assert isinstance(by_id["part-content"][0], TextPart)
    assert isinstance(by_id["part-content"][1], MediaReference)


def test_mixed_format_directory_requires_explicit_format(tmp_path: Path) -> None:
    source = tmp_path / "mixed"
    source.mkdir()
    (source / "one.json").write_text('{"id":"one"}', encoding="utf-8")
    (source / "two.csv").write_text("id\ntwo\n", encoding="utf-8")
    dataset = DatasetConfig(
        path=source,
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "prepared",
    )

    with pytest.raises(DatasetReadError, match="multiple dataset formats"):
        PreparedDatasetScope.acquire(dataset, FixedConcurrencyConfig(concurrency=1))
