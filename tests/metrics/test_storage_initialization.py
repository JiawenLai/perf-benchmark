"""Initialize the Arrow/DuckDB ingestion path before admitting requests."""

from perf_benchmark.pipeline.results.metrics import MetricsRuntime

import asyncio

import pytest

from perf_benchmark.plugins.metrics.standard import backend as module
from perf_benchmark.plugins.metrics.standard.storage import TURN_SCHEMA, _arrow_table


def test_open_initializes_ingestion_without_adding_facts(monkeypatch):
    calls = []
    original = module._arrow_table

    def capture(rows, schema):
        calls.append((len(rows), schema))
        return original(rows, schema)

    monkeypatch.setattr(module, "_arrow_table", capture)
    backend = module.StandardMetricsBackend({}, seed=1)
    try:
        backend.open()
        assert calls == [(0, TURN_SCHEMA)]
        for table in ("turns", "attempts", "sessions", "itl"):
            assert backend.db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
        assert backend.occupancy.db.execute("SELECT count(*) FROM occupancy").fetchone() == (0,)
        assert all(not rows for rows in backend._pending.values())
        with pytest.raises(Exception, match="batch_facts"):
            backend.db.execute("SELECT * FROM batch_facts")
    finally:
        backend.close()


def test_empty_arrow_table_preserves_schema():
    table = _arrow_table([], TURN_SCHEMA)
    assert table.num_rows == 0
    assert table.schema == TURN_SCHEMA


@pytest.mark.asyncio
async def test_ingestion_initialization_failure_closes_backend(monkeypatch):
    from perf_benchmark.pipeline.context import MetricsContext
    from perf_benchmark.runtime.cancellation import CancellationToken

    backend = module.StandardMetricsBackend({}, seed=1)
    calls = []
    original_close = backend.close

    def fail(rows, schema):
        raise RuntimeError("ingestion initialization failed")

    def close():
        calls.append("close")
        original_close()

    class Plugin:
        def create_backend(self, *, seed):
            return backend

    monkeypatch.setattr(module, "_arrow_table", fail)
    monkeypatch.setattr(backend, "close", close)
    with pytest.raises(RuntimeError, match="ingestion initialization failed"):
        await MetricsRuntime.create(
            Plugin(), MetricsContext(CancellationToken(), 1), publish_results=lambda _: None, wait_for_results=lambda: asyncio.sleep(0),
        )
    assert calls == ["close"]
    assert backend.temporary is None
