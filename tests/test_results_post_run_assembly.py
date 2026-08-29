from __future__ import annotations

from support import configured_effective_config

import sqlite3
from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from perf_benchmark.application.run.benchmark import run_benchmark
from perf_benchmark.application.composition.assembly import build_plugin_graph
from perf_benchmark.cli.runtime import build_parser
from perf_benchmark.config import (
    ClosedLoopTrialsConfig,
    DatasetConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding


def _build_graph(config):
    binding = resolve_profile_binding(
        config.dataset.profile, config.dataset.profile_settings
    )
    return build_plugin_graph(
        config,
        profile_binding=binding,
        input_kind=binding.definition.capabilities.input_kinds[0],
    )


@asynccontextmanager
async def _chat_server():
    async def handler(_request):
        return web.json_response(
            {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    app = web.Application()
    app.router.add_post("/chat", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        yield f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_run_executes_configured_exporters_in_order_after_fact_commit(
    tmp_path, write_jsonl
) -> None:
    source = write_jsonl(
        "requests.jsonl",
        [{"id": "one", "messages": [{"role": "user", "content": "hi"}]}],
    )
    result_db = tmp_path / "results.db"
    csv_output = tmp_path / "report.csv"
    html_output = tmp_path / "report.html"
    async with _chat_server() as base_url:
        result = await run_benchmark(
            configured_effective_config(
                target=TargetConfig(
                    base_url=base_url,
                    model="m",
                    protocol={"kind": "openai-chat", "endpoint": "/chat", "stream": False},
                ),
                dataset=DatasetConfig(
                    path=source,
                    profile="openai-messages",
                    work_dir=tmp_path / "work",
                ),
                trials=ClosedLoopTrialsConfig(
                    concurrencies=1,
                    measured_candidates_count=1,
                ),
                warmup={"kind": "disabled"},
                results=ResultsConfig(
                    database=result_db,
                    reporters=(),
                    exporters=(
                        {"kind": "csv", "output": csv_output},
                        {"kind": "html", "output": html_output},
                    ),
                ),
            )
        )

    assert csv_output.is_file() and html_output.is_file()
    with sqlite3.connect(result_db) as connection:
        assert connection.execute(
            "SELECT status FROM runs WHERE run_id=?", (result.run_id,)
        ).fetchone()[0] == "completed"
        assert connection.execute("SELECT COUNT(*) FROM post_process_executions").fetchone()[0] == 0
    with sqlite3.connect(tmp_path / "result-projections" / "post-process.sqlite3") as connection:
        executions = connection.execute(
            "SELECT implementation_identity, status, artifact_identity "
            "FROM post_process_executions ORDER BY rowid"
        ).fetchall()
    assert [row[0] for row in executions] == ["csv-exporter@1", "html-exporter@1"]
    assert all(row[1] == "succeeded" and len(row[2]) == 64 for row in executions)


def test_explicit_export_cli_does_not_accept_config() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(
            ["export", "--config", "export.yaml", "--db", "results.db", "--run-id", "run"]
        )


def test_post_run_plugin_identity_is_frozen_during_run_assembly(tmp_path) -> None:
    source = tmp_path / "requests.jsonl"
    source.touch()
    config = configured_effective_config(
        target=TargetConfig(base_url="http://localhost"),
        dataset=DatasetConfig(
            path=source,
            profile="openai-messages",
            work_dir=tmp_path / "work",
        ),
        trials=ClosedLoopTrialsConfig(
            concurrencies=1,
            measured_candidates_count=1,
        ),
        results=ResultsConfig(
            database=tmp_path / "results.db",
            exporters=({"kind": "html", "output": tmp_path / "report.html"},),
        ),
    )

    graph = _build_graph(config)

    assert [item.name for item in graph.plugins("reporter")] == ["console-reporter"]
    assert [item.name for item in graph.plugins("exporter")] == ["html-exporter"]
    assert graph.plugin("exporter").config == {"output": str(tmp_path / "report.html")}


def test_mysql_sink_can_be_configured_directly_as_a_result_sink(tmp_path) -> None:
    source = tmp_path / "requests.jsonl"
    source.touch()
    config = configured_effective_config(
        target=TargetConfig(base_url="http://localhost"),
        dataset=DatasetConfig(
            path=source,
            profile="openai-messages",
            work_dir=tmp_path / "work",
        ),
        trials=ClosedLoopTrialsConfig(
            concurrencies=1,
            measured_candidates_count=1,
        ),
        results=ResultsConfig(
            database=tmp_path / "results.db",
            reporters=(),
            sinks=({"kind": "mysql"},),
        ),
    )

    graph = _build_graph(config)

    assert config.results.remote_enabled
    assert graph.plugin("result-sink").name == "mysql-result-sink"
    assert graph.plugin("result-sink").config == {"connect_timeout_s": 5.0}
    assert "secret" not in str(graph.plugin("result-sink").manifest())
    assert "password" not in config.results.model_dump(mode="json")["sinks"][0]
