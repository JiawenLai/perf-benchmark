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


def test_arrow_batch_prepared_dataset_reaches_workload_feed(tmp_path: Path) -> None:
    source = tmp_path / "requests.jsonl"
    source.write_text(
        '{"id":"request-1","messages":[{"role":"user","content":"hello"}],'
        '"usage":{"prompt_tokens":1,"completion_tokens":1},'
        '"token_name":"test-user","created":"2026-08-07T10:00:00Z",'
        '"metadata":{"answer":"world"}}\n',
        encoding="utf-8",
    )
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared",
        ingest_batch_rows=2,
        ingest_batch_bytes=4096,
    )

    with PreparedDatasetScope.acquire(
        dataset,
        FixedConcurrencyConfig(concurrency=1),
    ) as prepared:
        assert prepared.manifest.diagnostics.data_plane == "canonical-sqlite"
        selection = configured_selection_assembly(
            tmp_path / "selections", SelectionConfigModel()
        ).apply(prepared, run_id="arrow-tracer")
        units = asyncio.run(_consume(selection))

    assert [unit.unit_id for unit in units] == ["request-1"]
    request = units[0].request
    assert isinstance(request.input, ChatInput)
    assert request.input.messages[0].content == "hello"
    assert "source_ref" not in request.metadata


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
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "token_name": "test-user",
            "created": "2026-08-07T10:00:00Z",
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
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "token_name": "test-user",
                "created": "2026-08-07T10:00:01Z",
            },
    )
    for index, row in enumerate(rows):
        (shard / f"{index}.json").write_text(json.dumps(row), encoding="utf-8")

    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "prepared",
        ingest_batch_rows=2,
        ingest_batch_bytes=4096,
    )
    with PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        assert prepared.manifest.raw_count == 2
        assert prepared.manifest.diagnostics.data_plane == "canonical-sqlite"
        selection = configured_selection_assembly(
            tmp_path / "selections", SelectionConfigModel()
        ).apply(prepared, run_id="recursive")
        units = asyncio.run(_consume(selection))

    by_id = {unit.unit_id: unit.request.input.messages[0].content for unit in units}
    assert by_id["text-content"] == "hello"
    assert isinstance(by_id["part-content"][0], TextPart)
    assert isinstance(by_id["part-content"][1], MediaReference)


def test_json_loader_uses_only_its_declared_directory_formats(tmp_path: Path) -> None:
    source = tmp_path / "mixed"
    source.mkdir()
    (source / "one.json").write_text(
        '{"id":"one","messages":[{"role":"user","content":"one"}],'
        '"usage":{"prompt_tokens":1,"completion_tokens":1},'
        '"token_name":"test-user","created":"2026-08-07T10:00:00Z"}',
        encoding="utf-8",
    )
    (source / "two.csv").write_text("id\ntwo\n", encoding="utf-8")
    dataset = DatasetConfig(
        path=source,
        loader_settings={"format": "json"},
        profile="openai-messages",
        work_dir=tmp_path / "prepared",
    )

    with PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        assert prepared.manifest.raw_count == 1
