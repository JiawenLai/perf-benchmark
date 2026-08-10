from __future__ import annotations

from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from perf_benchmark.application import components as component_module
from perf_benchmark.application import load_executor as load_executor_module
from perf_benchmark.application import workload_preparer as workload_preparer_module
from perf_benchmark.application.load_executor import LoadExecutionIntent, LoadExecutor
from perf_benchmark.application.workload_preparer import PreparationIntent, WorkloadPreparer
from perf_benchmark.config import (
    ClosedLoopTrialsConfig,
    DatasetConfig,
    EffectiveConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.core.plugins import PluginRegistry
from perf_benchmark.datasets.preparation.executions import PreparationSuccessRef


@asynccontextmanager
async def _target_service(requests: list[dict[str, str]]):
    async def chat(request: web.Request):
        requests.append(dict(request.headers))
        return web.json_response(
            {
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", chat)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        port = site._server.sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_load_execution_consumes_the_prepared_runtime_graph_without_resolution(
    tmp_path, write_jsonl, monkeypatch
) -> None:
    requests: list[dict[str, str]] = []
    source = write_jsonl(
        "request.jsonl",
        [{"id": "one", "messages": [{"role": "user", "content": "hello"}]}],
    )
    async with _target_service(requests) as base_url:
        config = EffectiveConfig(
            target=TargetConfig(
                base_url=base_url,
                model="configured-model",
                protocol={"kind": "openai-chat", "stream": False},
            ),
            dataset=DatasetConfig(
                path=source,
                profile="openai-messages",
                work_dir=tmp_path / "work",
                cache_policy="run-scoped",
            ),
            trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
            warmup={"kind": "disabled"},
            results=ResultsConfig(database=tmp_path / "results.db", reporters=()),
        )

        built_for_models = []
        original_graph_builder = workload_preparer_module.build_component_graph

        def recording_graph_builder(config, **kwargs):
            built_for_models.append(config.target.model)
            return original_graph_builder(config, **kwargs)

        monkeypatch.setattr(
            workload_preparer_module, "build_component_graph", recording_graph_builder
        )

        async def preflight_model(*_args):
            return "resolved-model"

        diagnostic_inputs = []

        async def probe_server_diagnostics(graph, api_key):
            diagnostic_inputs.append((graph, api_key))
            return {}

        plan = await WorkloadPreparer(
            preflight_model=preflight_model,
            probe_server_diagnostics=probe_server_diagnostics,
        ).prepare(PreparationIntent(config, "runtime-secret"))
        frozen_graph = plan.component_graph
        frozen_bindings = tuple(
            (binding.category, binding.name, binding.factory) for binding in frozen_graph.bindings
        )
        assert built_for_models == ["configured-model"]
        assert diagnostic_inputs == [(frozen_graph, "runtime-secret")]

        def unexpected_graph_build(*_args, **_kwargs):
            raise AssertionError("Load Execution rebuilt the Runtime Component Graph")

        def unexpected_registry_resolution(*_args, **_kwargs):
            raise AssertionError("Load Execution resolved a Plugin Registry")

        monkeypatch.setattr(component_module, "build_component_graph", unexpected_graph_build)
        monkeypatch.setattr(
            load_executor_module,
            "build_component_graph",
            unexpected_graph_build,
            raising=False,
        )
        monkeypatch.setattr(PluginRegistry, "resolve", unexpected_registry_resolution)

        phase_executor_type = load_executor_module.TrialPhaseExecutor
        received_graphs = []

        class GraphCapturingPhaseExecutor(phase_executor_type):
            def __init__(self, *args, component_graph, **kwargs):
                received_graphs.append(component_graph)
                super().__init__(*args, component_graph=component_graph, **kwargs)

        monkeypatch.setattr(load_executor_module, "TrialPhaseExecutor", GraphCapturingPhaseExecutor)
        try:
            await LoadExecutor().execute(
                LoadExecutionIntent(
                    plan,
                    PreparationSuccessRef("preparation-test", ()),
                    target_api_key="runtime-secret",
                )
            )
        finally:
            plan.scope.release()

    assert received_graphs == [frozen_graph]
    assert (
        tuple(
            (binding.category, binding.name, binding.factory)
            for binding in plan.component_graph.bindings
        )
        == frozen_bindings
    )
    assert requests[0]["Authorization"] == "Bearer runtime-secret"
    assert "runtime-secret" not in repr(plan)
    assert "runtime-secret" not in str(plan.component_graph.manifest())
