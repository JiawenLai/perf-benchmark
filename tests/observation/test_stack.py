"""Explicit real-Alloy integration; inference metrics are clearly marked fixtures."""

import asyncio
import json
import os
from pathlib import Path
from time import time, time_ns
from uuid import uuid4

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
import pytest

ROOT = Path(__file__).resolve().parents[2] / "examples/observation"
pytestmark = pytest.mark.skipif(
    os.getenv("PERF_BENCHMARK_OBSERVATION_STACK") != "1", reason="requires the explicit Alloy four-signal stack",
)


async def test_engine_targets_reload_and_preserve_native_metrics():
    target_file = ROOT / "targets/engines.json"
    original = target_file.read_bytes()
    if json.loads(original):
        pytest.skip("engine fixture requires an empty target file; existing service targets are preserved")
    servers, targets, addresses = [], [], {}
    try:
        for engine, metric in (("vllm", "num_requests_running"), ("sglang", "num_running_reqs")):
            async def metrics(request, prefix=engine, name=metric):
                return web.Response(text=(
                    f"# TYPE {prefix}:{name} gauge\n"
                    f'{prefix}:{name}{{model_name="integration-fixture"}} 7\n'
                ), content_type="text/plain")

            app = web.Application()
            app.router.add_get("/metrics", metrics)
            server = TestServer(app, host="0.0.0.0")
            await server.start_server()
            servers.append(server)
            address = f"host.docker.internal:{server.port}"
            addresses[engine] = address
            targets.append({"targets": [address], "labels": {
                "engine": engine, "service_name": engine, "source": "integration-fixture",
            }})
        target_file.write_text(json.dumps(targets) + "\n")
        async with ClientSession() as client, asyncio.timeout(30):
            for engine, name in (("vllm", "num_requests_running"), ("sglang", "num_running_reqs")):
                query = f'{engine}:{name}{{job="inference",instance="{addresses[engine]}"}}'
                while True:
                    async with client.get("http://127.0.0.1:9090/api/v1/query", params={"query": query}) as response:
                        response.raise_for_status()
                        results = (await response.json())["data"]["result"]
                    if results:
                        assert results[0]["metric"]["engine"] == engine
                        assert results[0]["metric"]["model_name"] == "integration-fixture"
                        assert float(results[0]["value"][1]) == 7
                        break
                    await asyncio.sleep(.2)
    finally:
        target_file.write_bytes(original)
        for server in servers:
            await server.close()


async def test_alloy_routes_otlp_logs_and_real_cpu_profiles():
    pytest.importorskip("opentelemetry.proto")
    from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
    from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
    from opentelemetry.proto.logs.v1.logs_pb2 import LogRecord, ResourceLogs, ScopeLogs
    from opentelemetry.proto.resource.v1.resource_pb2 import Resource

    marker = "observation-fixture-" + uuid4().hex
    payload = ExportLogsServiceRequest(resource_logs=[ResourceLogs(
        resource=Resource(attributes=[KeyValue(key="service.name", value=AnyValue(string_value="observation-fixture"))]),
        scope_logs=[ScopeLogs(log_records=[LogRecord(
            time_unix_nano=time_ns(), severity_text="INFO", body=AnyValue(string_value=marker),
        )])],
    )]).SerializeToString()
    async with ClientSession() as client:
        async with client.post("http://127.0.0.1:4318/v1/logs", data=payload,
                               headers={"Content-Type": "application/x-protobuf"}) as response:
            response.raise_for_status()
        async with asyncio.timeout(30):
            while True:
                async with client.get("http://127.0.0.1:3100/loki/api/v1/query_range", params={
                    "query": '{service_name="observation-fixture"} |= "' + marker + '"',
                }) as response:
                    response.raise_for_status()
                    logs = (await response.json())["data"]["result"]
                if any(marker in entry[1] for stream in logs for entry in stream["values"]):
                    break
                await asyncio.sleep(.2)
        async with asyncio.timeout(60):
            while True:
                end = int(time() * 1000)
                async with client.post("http://127.0.0.1:4040/querier.v1.QuerierService/SelectMergeStacktraces", json={
                    "profileTypeID": "process_cpu:cpu:nanoseconds:cpu:nanoseconds",
                    "labelSelector": '{service_name="alloy"}', "start": end - 300000, "end": end,
                    "maxNodes": 128,
                }) as response:
                    response.raise_for_status()
                    profile = await response.json()
                if int(profile.get("flamegraph", {}).get("total", 0)) > 0:
                    break
                await asyncio.sleep(.5)
