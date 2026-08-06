from __future__ import annotations

import sqlite3
from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from perf_benchmark.application import run_benchmark
from perf_benchmark.application.components import build_component_graph
from perf_benchmark.cli.runtime import build_parser
from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    FixedConcurrencyConfig,
    ResultsConfig,
    TargetConfig,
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
            EffectiveConfig(
                target=TargetConfig(
                    base_url=base_url,
                    model="m",
                    protocol={"kind": "openai-chat", "endpoint": "/chat", "stream": False},
                ),
                dataset=DatasetConfig(
                    path=source,
                    reader={"kind": "jsonl"},
                    adapter={"kind": "openai-messages"},
                    work_dir=tmp_path / "work",
                ),
                workload=FixedConcurrencyConfig(concurrency=1),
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
        executions = connection.execute(
            "SELECT plugin_name, plugin_version, status, artifact_path, artifact_hash "
            "FROM post_process_executions ORDER BY rowid"
        ).fetchall()
    assert [row[0] for row in executions] == ["csv", "html"]
    assert all(row[1] == "1" and row[2] == "completed" for row in executions)
    assert [row[3] for row in executions] == [str(csv_output), str(html_output)]
    assert all(len(row[4]) == 64 for row in executions)


def test_explicit_export_cli_does_not_accept_config() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(
            ["export", "--config", "export.toml", "--db", "results.db", "--run-id", "run"]
        )


def test_post_run_plugin_identity_is_frozen_during_run_assembly(tmp_path) -> None:
    source = tmp_path / "requests.jsonl"
    source.touch()
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://localhost"),
        dataset=DatasetConfig(
            path=source,
            reader={"kind": "jsonl"},
            adapter={"kind": "openai-messages"},
            work_dir=tmp_path / "work",
        ),
        workload=FixedConcurrencyConfig(concurrency=1),
        results=ResultsConfig(
            database=tmp_path / "results.db",
            exporters=({"kind": "html", "output": tmp_path / "report.html"},),
        ),
    )

    graph = build_component_graph(config)

    assert [item.name for item in graph.plugins("reporter")] == ["console"]
    assert [item.name for item in graph.plugins("exporter")] == ["html"]
    assert graph.plugin("exporter").config == {"output": str(tmp_path / "report.html")}


def test_mysql_sink_can_be_configured_directly_as_a_result_sink(tmp_path) -> None:
    source = tmp_path / "requests.jsonl"
    source.touch()
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://localhost"),
        dataset=DatasetConfig(
            path=source,
            reader={"kind": "jsonl"},
            adapter={"kind": "openai-messages"},
            work_dir=tmp_path / "work",
        ),
        workload=FixedConcurrencyConfig(concurrency=1),
        results=ResultsConfig(
            database=tmp_path / "results.db",
            reporters=(),
            sinks=({"kind": "mysql", "host": "mysql.internal", "password": "secret"},),
        ),
    )

    graph = build_component_graph(config)

    assert config.results.remote_enabled
    assert graph.plugin("result-sink").name == "mysql"
    assert graph.plugin("result-sink").config["host"] == "mysql.internal"
    assert "secret" not in str(graph.plugin("result-sink").as_dict())
    assert config.results.model_dump(mode="json")["sinks"][0]["password"] == "secret"
