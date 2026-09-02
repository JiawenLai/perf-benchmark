from types import SimpleNamespace

import pyarrow as pa
import pytest

from perf_benchmark.pipeline.datasets import PreparedDatasetSource, SOURCE_ORDER_COLUMN


class _Events:
    def __init__(self) -> None:
        self.rows = []

    async def emit(self, name, **values) -> None:
        self.rows.append(values["data"]["rows"])


class _Dataset:
    def __init__(self) -> None:
        self.features = SimpleNamespace(
            arrow_schema=pa.schema([pa.field("text", pa.string())])
        )

    def with_format(self, name):
        assert name == "arrow"
        return self

    def iter(self, *, batch_size):
        assert batch_size == 2
        yield pa.Table.from_pylist([{"text": "a"}, {"text": "b"}])
        yield pa.Table.from_pylist([{"text": "c"}])


async def test_dataset_source_loads_one_batch_at_a_time_with_source_order(
    monkeypatch,
) -> None:
    import perf_benchmark.pipeline.datasets as datasets

    calls = 0

    async def to_thread(function, *args):
        nonlocal calls
        calls += 1
        return function(*args)

    monkeypatch.setattr(datasets.asyncio, "to_thread", to_thread)
    events = _Events()
    source = PreparedDatasetSource(
        _Dataset(), 2, SimpleNamespace(run=SimpleNamespace(events=events))
    )

    batches = [batch async for batch in source.batches()]

    assert [batch.num_rows for batch in batches] == [2, 1]
    assert [
        value.as_py()
        for batch in batches
        for value in batch.column(
            batch.schema.get_field_index(SOURCE_ORDER_COLUMN)
        )
    ] == [0, 1, 2]
    assert calls == 3
    assert events.rows == [2, 1]
    with pytest.raises(RuntimeError, match="only be consumed once"):
        await anext(source.batches())
