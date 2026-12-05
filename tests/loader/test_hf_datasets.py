
from perf_benchmark.pipeline.context import LoaderContext
import json
import os
from threading import Event, Thread
import warnings

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.preparation.datasets import LoaderHost, SOURCE_ORDER_COLUMN
from perf_benchmark.plugins.loader.hf_datasets import HFDatasetsLoader, parse_settings


async def _rows(settings, run_context):
    run = Run(name="loader")
    run_ctx = run_context("loader", settings, run)
    ctx = LoaderContext(run_ctx.base_dir, run_ctx.cancellation)
    source = await LoaderHost(
        HFDatasetsLoader(parse_settings(settings)), events=run_ctx.events
    ).open(ctx)
    try:
        return [
            row async for batch in source.batches() for row in batch.to_pylist()
        ], run
    finally:
        await source.close()


async def test_hf_saved_dataset_dict_loads_only_the_configured_split(tmp_path, run_context) -> None:
    from datasets import Dataset, DatasetDict

    directory = tmp_path / "saved"
    DatasetDict({name: Dataset.from_dict({"text": [name]}) for name in ("train", "test")}).save_to_disk(directory)
    settings = {"dataset": str(directory), "split": "test", "cache_dir": str(tmp_path / "cache")}
    rows, _ = await _rows(settings, run_context)
    assert [row["text"] for row in rows] == ["test"]
    with pytest.raises(ValueError, match="available splits: test, train"):
        await _rows(settings | {"split": "validation"}, run_context)


def test_hf_datasets_settings_reject_unknown_keys() -> None:
    with pytest.raises(ValueError, match="unknown hf-datasets settings"):
        parse_settings({"dataset": "json", "split": "train", "mystery": True})


@pytest.mark.parametrize("builder,suffix", [
    ("text", ".txt"), ("csv", ".csv"), ("json", ".json"),
    ("json", ".jsonl"), ("parquet", ".parquet"), ("arrow", ".arrow"),
])
async def test_hf_datasets_prepares_common_local_formats(
    builder, suffix, tmp_path, run_context, monkeypatch
) -> None:
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    path = tmp_path / f"data{suffix}"
    cache = tmp_path / "cache"
    table = pa.table({"question": ["first", "second"], "value": [1, 2]})
    if builder == "text":
        path.write_text("first\nsecond\n")
    elif builder == "csv":
        path.write_text("question,value\nfirst,1\nsecond,2\n")
    elif suffix == ".json":
        path.write_text(json.dumps(table.to_pylist()))
    elif builder == "json":
        path.write_text("".join(json.dumps(row) + "\n" for row in table.to_pylist()))
    elif builder == "parquet":
        pq.write_table(table, path)
    else:
        with path.open("wb") as stream, pa.ipc.new_stream(stream, table.schema) as writer:
            writer.write_table(table)
    rows, run = await _rows({
        "dataset": builder, "data_files": [str(path)], "split": "train",
        "cache_dir": str(cache),
    }, run_context)
    assert [row[SOURCE_ORDER_COLUMN] for row in rows] == [0, 1]
    assert run.event_counts["loader.batch.loaded"] >= 1
    assert any(cache.rglob("*.arrow"))


async def test_hf_cache_refreshes_after_local_source_change(tmp_path, run_context) -> None:
    path = tmp_path / "data.jsonl"
    settings = {
        "dataset": "json", "data_files": [str(path)], "split": "train",
        "cache_dir": str(tmp_path / "cache"),
    }
    path.write_text('{"question":"first"}\n')
    first, _ = await _rows(settings, run_context)
    path.write_text('{"question":"second"}\n')
    second, _ = await _rows(settings, run_context)
    assert first[0]["question"] == "first"
    assert second[0]["question"] == "second"


async def test_hf_fingerprint_is_available_before_reading_and_tracks_source(tmp_path, run_context) -> None:
    path = tmp_path / "data.jsonl"
    settings = {
        "dataset": "json", "data_files": [str(path)], "split": "train",
        "cache_dir": str(tmp_path / "cache"),
    }

    async def fingerprint(batch_rows):
        selected = {**settings, "batch_rows": batch_rows}
        run_ctx = run_context("loader", selected, Run(name="fingerprint"))
        source = await LoaderHost(
            HFDatasetsLoader(parse_settings(selected)), events=run_ctx.events,
        ).open(LoaderContext(run_ctx.base_dir, run_ctx.cancellation))
        try:
            assert source.rows_read == 0
            assert isinstance(source.fingerprint, str) and source.fingerprint
            return source.fingerprint
        finally:
            await source.close()

    path.write_text('{"question":"first"}\n')
    first = await fingerprint(1)
    assert await fingerprint(128) == first
    path.write_text('{"question":"changed source"}\n')
    assert await fingerprint(1) != first


async def test_hf_datasets_caches_multiline_json_objects_with_mixed_content(
    tmp_path, run_context, monkeypatch
) -> None:
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    path = tmp_path / "record.json"
    record = {
        "messages": [
            {"role": "user", "content": "plain"},
            {"role": "user", "content": [{"type": "text", "text": "nested"}]},
        ]
    }
    path.write_text(json.dumps(record, indent=2))
    settings = {
        "dataset": "json", "data_files": [str(path)], "split": "train",
        "cache_dir": str(tmp_path / "cache"),
    }
    rows, _ = await _rows(settings, run_context)
    assert json.loads(rows[0]["messages"]) == record["messages"]
    assert any((tmp_path / "cache").rglob("*.arrow"))


async def test_json_field_loads_records_inside_a_top_level_object(tmp_path, run_context):
    path = tmp_path / "records.json"
    path.write_text(json.dumps({"data": [{"question": "first"}, {"question": "second"}]}))
    rows, _ = await _rows({"dataset": "json", "data_files": str(path), "split": "train",
                           "load_kwargs": {"field": "data"}, "cache_dir": str(tmp_path / "cache")}, run_context)
    assert [row["question"] for row in rows] == ["first", "second"]


async def test_local_json_object_uses_the_configured_encoding(tmp_path, run_context):
    path = tmp_path / "record.json"
    path.write_text('{"question":"你好"}', encoding="utf-16")
    rows, _ = await _rows(
        {"dataset": "json", "data_files": str(path), "split": "train",
         "load_kwargs": {"encoding": "utf-16"}, "cache_dir": str(tmp_path / "cache")},
        run_context,
    )
    assert [row["question"] for row in rows] == ["你好"]


async def test_hf_datasets_orders_local_directory(tmp_path, run_context) -> None:
    directory = tmp_path / "parts"
    directory.mkdir()
    (directory / "b.jsonl").write_text('{"question":"b"}\n')
    (directory / "a.jsonl").write_text('{"question":"a"}\n')
    (directory / "part-10.jsonl").write_text('{"question":"part-10"}\n')
    (directory / "part-2.jsonl").write_text('{"question":"part-2"}\n')
    rows, _ = await _rows({
        "dataset": "json", "data_files": str(directory), "split": "train",
        "cache_dir": str(tmp_path / "cache"),
    }, run_context)
    assert [row["question"] for row in rows] == ["a", "b", "part-2", "part-10"]


async def test_hf_datasets_only_reads_descendants_when_requested(tmp_path, run_context) -> None:
    directory = tmp_path / "parts"
    nested = directory / "sub"
    nested.mkdir(parents=True)
    (directory / "top.jsonl").write_text('{"question":"top"}\n')
    (nested / "part-10.jsonl").write_text('{"question":"10"}\n')
    (nested / "part-2.jsonl").write_text('{"question":"2"}\n')
    (nested / ".private.jsonl").write_text('{"question":"hidden"}\n')
    (nested / "linked.jsonl").symlink_to(directory / "top.jsonl")
    settings = {"dataset": "json", "data_files": str(directory),
                "split": "train", "cache_dir": str(tmp_path / "cache")}
    ordinary, _ = await _rows(settings, run_context)
    recursive, _ = await _rows(settings | {"recursive": True}, run_context)
    single, _ = await _rows(settings | {"recursive": True, "data_files": str(directory / "top.jsonl")}, run_context)
    assert [row["question"] for row in ordinary] == ["top"]
    assert [row["question"] for row in recursive] == ["top", "2", "10"]
    assert [row["question"] for row in single] == ["top"]


async def test_hf_datasets_does_not_fork_from_loader_thread(
    tmp_path,
    run_context,
    monkeypatch,
) -> None:
    paths = []
    for index in range(9):
        path = tmp_path / f"record-{index}.json"
        path.write_text(json.dumps({"question": f"question-{index}"}))
        paths.append(str(path))

    started = Event()
    stop = Event()
    thread = Thread(target=lambda: (started.set(), stop.wait()))
    thread.start()
    started.wait()
    forks = []
    real_fork = os.fork

    def tracked_fork():
        forks.append(True)
        return real_fork()

    monkeypatch.setattr(os, "fork", tracked_fork)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            rows, _ = await _rows(
                {
                    "dataset": "json",
                    "data_files": paths,
                    "split": "train",
                    "cache_dir": str(tmp_path / "cache"),
                },
                run_context,
            )
    finally:
        stop.set()
        thread.join()

    assert [row["question"] for row in rows] == [
        f"question-{index}" for index in range(9)
    ]
    assert forks == []
