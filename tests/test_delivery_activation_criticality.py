"""Delivery Activation criticality is honored during post-process projection."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from perf_benchmark.application.composition.assembly import PluginGraph, ResolvedSlot
from perf_benchmark.application.run.benchmark import _post_process_projection
from perf_benchmark.plugins.host.catalog import PluginActivation
from perf_benchmark.results.result_projection import ResultProjectionRef


def _exporter(name: str, *, criticality: str, output: Path) -> PluginActivation:
    return PluginActivation(
        name=name,
        plugin="html-exporter",
        version="1",
        scope="execution",
        config={"output": str(output)},
        criticality=criticality,
        provides=("exporter",),
    )


def _graph(*exporters: PluginActivation) -> PluginGraph:
    bindings = tuple(
        PluginActivation(
            name=item.name,
            plugin=item.plugin,
            version=item.version,
            scope=item.scope,
            config=dict(item.config),
            criticality=item.criticality,
            provides=item.provides,
            order=index,
        )
        for index, item in enumerate(exporters)
    )
    return PluginGraph(
        bindings,
        (
            ResolvedSlot("reporter", ("reporter",), 0, None),
            ResolvedSlot("exporter", ("exporter",), 0, None),
        ),
    )


def _config(tmp_path: Path) -> SimpleNamespace:
    database = tmp_path / "results.db"
    database.touch()
    return SimpleNamespace(
        results=SimpleNamespace(database=database, remote_enabled=False)
    )


def _projection(tmp_path: Path) -> ResultProjectionRef:
    location = tmp_path / "projection.sqlite3"
    location.touch()
    return ResultProjectionRef(
        location,
        "projection-id",
        "facts-id",
        "contract",
        "formula",
        "run-a",
    )


@pytest.mark.asyncio
async def test_required_exporter_failure_aborts_post_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempted: list[str] = []

    def boom(self, projection, *, kind, implementation_identity, config, operation):
        del projection, kind, config, operation
        attempted.append(implementation_identity)
        raise RuntimeError("required exporter failed")

    monkeypatch.setattr(
        "perf_benchmark.application.run.benchmark.ProjectionPostProcessor.execute",
        boom,
    )
    graph = _graph(
        _exporter("required-export", criticality="required", output=tmp_path / "out.html")
    )

    with pytest.raises(RuntimeError, match="required exporter failed"):
        await _post_process_projection(
            _projection(tmp_path),
            _config(tmp_path),
            graph,
            None,
        )

    assert attempted == ["required-export@1"]


@pytest.mark.asyncio
async def test_optional_exporter_failure_continues_without_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempted: list[str] = []
    succeeded: list[str] = []

    def execute(self, projection, *, kind, implementation_identity, config, operation):
        del projection, kind, config, operation
        attempted.append(implementation_identity)
        if implementation_identity.startswith("optional-export@"):
            raise RuntimeError("optional exporter failed")
        succeeded.append(implementation_identity)
        return SimpleNamespace(execution_id="ok")

    monkeypatch.setattr(
        "perf_benchmark.application.run.benchmark.ProjectionPostProcessor.execute",
        execute,
    )
    graph = _graph(
        _exporter("optional-export", criticality="optional", output=tmp_path / "opt.html"),
        _exporter("required-export", criticality="required", output=tmp_path / "req.html"),
    )

    await _post_process_projection(
        _projection(tmp_path),
        _config(tmp_path),
        graph,
        None,
    )

    assert attempted == ["optional-export@1", "required-export@1"]
    assert succeeded == ["required-export@1"]
