from pathlib import Path

import pyarrow as pa
import pytest

from perf_benchmark.pipeline.context import LoaderContext
from perf_benchmark.pipeline.contracts.loader import LoaderPlugin
from perf_benchmark.pipeline.preparation.datasets import LoaderHost, SOURCE_ORDER_COLUMN
from perf_benchmark.runtime.cancellation import CancellationToken


class _Events:
    def __init__(self) -> None:
        self.rows = []

    async def emit(self, name, **values) -> None:
        self.rows.append(values["data"]["rows"])


class _RawSource:
    schema = pa.schema([pa.field("text", pa.string())])

    def __init__(self, batches=None) -> None:
        self._batches = batches or (
            pa.record_batch([["a", "b"]], schema=self.schema),
            pa.record_batch([["c"]], schema=self.schema),
        )
        self.closed = False

    def batches(self):
        yield from self._batches

    async def close(self) -> None:
        self.closed = True


class _Loader(LoaderPlugin):
    def __init__(self, source: _RawSource) -> None:
        self.source = source

    async def open(self, ctx: LoaderContext) -> _RawSource:
        assert ctx.base_dir == Path("/fixture")
        return self.source


def _context() -> LoaderContext:
    return LoaderContext(
        Path("/fixture"),
        CancellationToken(),
    )


async def test_loader_host_adds_global_source_order_and_consumes_once(
    monkeypatch,
) -> None:
    import perf_benchmark.pipeline.preparation.datasets as datasets

    calls = 0

    async def to_thread(function, *args):
        nonlocal calls
        calls += 1
        return function(*args)

    monkeypatch.setattr(datasets.asyncio, "to_thread", to_thread)
    events = _Events()
    raw = _RawSource()
    source = await LoaderHost(_Loader(raw), events=events).open(_context())

    batches = [batch async for batch in source.batches()]

    assert [batch.num_rows for batch in batches] == [2, 1]
    assert [
        value.as_py()
        for batch in batches
        for value in batch.column(batch.schema.get_field_index(SOURCE_ORDER_COLUMN))
    ] == [0, 1, 2]
    assert calls == 3
    assert events.rows == [2, 1]
    with pytest.raises(RuntimeError, match="only be consumed once"):
        await anext(source.batches())
    await source.close()
    assert raw.closed


async def test_loader_host_rejects_reserved_column_and_schema_drift() -> None:
    reserved = _RawSource()
    reserved.schema = pa.schema([pa.field(SOURCE_ORDER_COLUMN, pa.int64())])
    with pytest.raises(ValueError, match="reserved column"):
        await LoaderHost(_Loader(reserved), events=_Events()).open(_context())

    raw = _RawSource((pa.record_batch([[1]], names=["different"]),))
    source = await LoaderHost(_Loader(raw), events=_Events()).open(_context())
    with pytest.raises(TypeError, match="one Arrow schema"):
        _ = [batch async for batch in source.batches()]
    await source.close()
