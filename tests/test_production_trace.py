from __future__ import annotations

from support import dataset_plugin

from support import configured_benchmark

import json
import sqlite3
from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from perf_benchmark.application.run.benchmark import run_benchmark
from perf_benchmark.application.preparation.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.preparation.dataset_preparation import (
    resolve_dataset_preparation_route,
)
from perf_benchmark.config import (
    DatasetConfig,
    DisabledWarmupPluginConfig,
    ClosedLoopTrialsConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.scheduling.specs import FixedConcurrencyConfig
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.corpus import record_to_obj
from perf_benchmark.datasets.preparation import PreparedDatasetStore
from perf_benchmark.core.models import WorkloadView
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction
from perf_benchmark.corpus.normalization import (
    BatchContext,
    BatchLimits,
    InputBatch,
    canonical_records,
    normalize_batch,
    source_record_batch,
)
from perf_benchmark.plugins.protocol.openai_chat.runtime import (
    OpenAIChatClient,
    OpenAIChatEncoder,
    OpenAIChatTarget,
)


def _acquire(dataset, workload):
    return PreparedDatasetScope.acquire(
        dataset.provider.config,
        workload,
        global_seed=2024,
        route=resolve_dataset_preparation_route(dataset.provider, workload),
        dataset_identity=dataset.manifest(),
    )


@asynccontextmanager
async def _echoing_error_server(observed):
    async def handler(request):
        body = await request.json()
        observed.append((body, request.headers.get("X-Tenant")))
        return web.json_response(
            {
                "echo": body["messages"][0]["content"],
                "tenant": request.headers.get("X-Tenant"),
            },
            status=400,
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


def _normalizer(**updates):
    values = {
        "body_allowlist": ("temperature",),
        "header_allowlist": ("x-tenant",),
        "max_record_bytes": 4096,
        "hmac_key": "local-test-key",
    }
    values.update(updates)
    return dataset_plugin(
        "production-trace-dataset",
        path="trace.jsonl",
        settings=values,
    ).provider.create_normalizer()


def _row(**updates):
    value = {
        "request_id": "production-id",
        "timestamp": "2026-01-02T03:04:05Z",
        "headers": {"X-Tenant": "private-tenant"},
        "request_body": {
            "model": "trace-model",
            "messages": [{"role": "user", "content": "private prompt"}],
            "max_tokens": 17,
            "temperature": 0.2,
        },
    }
    value.update(updates)
    return value


def _normalize_record(normalizer, record):
    provider = dataset_plugin(
        "production-trace-dataset",
        path="trace.jsonl",
        settings={
            "body_allowlist": ("temperature",),
            "header_allowlist": ("x-tenant",),
            "hmac_key": "local-test-key",
        },
    ).provider
    batch = InputBatch(
        source_record_batch([record]),
        BatchContext(
            ("trace.jsonl:1",),
            (0,),
            1,
            BatchLimits(8, 1024 * 1024, 8 * 1024 * 1024),
        ),
    )
    normalized = normalize_batch(
        normalizer,
        batch,
        "production-trace-dataset@2",
        capabilities=provider.capabilities,
        unit_kind="independent",
    )
    return next(canonical_records(next(normalized.batches)))


def test_trace_normalization_redacts_values_and_hashes_headers() -> None:
    result = _normalize_record(_normalizer(), _row())

    assert result.source_request_id == "production-id"
    assert result.requested_output_limit == 17
    assert result.metadata["trace_header_names"] == ("x-tenant",)
    assert "trace_headers" not in result.metadata
    assert "private-tenant" not in json.dumps(dict(result.metadata))
    assert "private-tenant" not in result.metadata["trace_header_digests"]["x-tenant"]
    assert result.metadata["trace_body_overrides"] == {"temperature": 0.2}
    assert result.metadata["trace_model"] == "trace-model"


def test_trace_rejects_unknown_body_headers_authorization_and_oversize() -> None:
    unknown = _row()
    unknown["request_body"]["seed"] = 1
    with pytest.raises(ValueError, match="not allowlisted"):
        _normalize_record(_normalizer(), unknown)

    authorization = _row(headers={"Authorization": "secret"})
    with pytest.raises(ValueError, match="reserved fields.*authorization"):
        _normalize_record(_normalizer(header_allowlist=("authorization",)), authorization)

    with pytest.raises(ValueError, match="exceeds max_record_bytes"):
        _normalize_record(_normalizer(max_record_bytes=20), _row())


@pytest.mark.parametrize(
    "header",
    (
        "Authorization",
        "Proxy-Authorization",
        "Cookie",
        "Set-Cookie",
        "Content-Type",
        "Content-Length",
        "Connection",
        "Keep-Alive",
        "Proxy-Authenticate",
        "TE",
        "Trailer",
        "Transfer-Encoding",
        "Upgrade",
    ),
)
def test_trace_reserved_headers_are_rejected_without_values(header: str) -> None:
    secret = "captured-header-secret"
    with pytest.raises(ValueError) as raised:
        _normalize_record(
            _normalizer(header_allowlist=(header.swapcase(),)),
            _row(headers={header: secret}),
        )

    message = str(raised.value)
    assert header.lower() in message.lower()
    assert secret not in message


def test_trace_rejects_duplicate_normalized_header_names_without_values() -> None:
    secret = "duplicate-header-secret"
    with pytest.raises(ValueError, match="duplicate normalized header") as raised:
        _normalize_record(
            _normalizer(),
            _row(headers={"X-Tenant": secret, "x-tenant": "second-secret"}),
        )

    assert secret not in str(raised.value)
    assert "second-secret" not in str(raised.value)


def test_trace_overrides_are_applied_before_target_middleware() -> None:
    normalized = _normalize_record(_normalizer(), _row())
    spec = RequestSpec(
        "run",
        "trial",
        "request",
        "attempt",
        normalized.source_request_id,
        None,
        None,
        normalized.model_input,
        normalized.requested_output_limit,
        metadata=normalized.metadata,
    )
    target = OpenAIChatTarget(
        "http://unused", "configured-model", extra_headers={"X-Tenant": "configured-tenant"}
    )
    client = OpenAIChatClient(target)
    request = client._prepare_request(OpenAIChatEncoder().encode(spec, target), spec)

    assert request.json_body["model"] == "trace-model"
    assert request.json_body["temperature"] == 0.2
    assert request.headers["X-Tenant"] == "configured-tenant"


def test_prepared_trace_redacts_header_values_and_cache_identity_is_stable(tmp_path) -> None:
    path = tmp_path / "trace.jsonl"
    path.write_text(json.dumps(_row()) + "\n", encoding="utf-8")
    dataset = dataset_plugin('production-trace-dataset', 
        path=path,
                work_dir=tmp_path / "work",
        settings={
            "body_allowlist": ("temperature",),
            "header_allowlist": ("x-tenant",),
            "hmac_key": "stable-key",
        },
    )
    first_scope = _acquire(dataset, FixedConcurrencyConfig(concurrency=1))
    second_scope = _acquire(dataset, FixedConcurrencyConfig(concurrency=1))
    try:
        first = first_scope.prepared
        second = second_scope.prepared
        assert first.snapshot_id == second.snapshot_id
        assert first.facts.diagnostics.data_plane == "canonical-parquet"
        construction = WorkloadConstruction(WorkloadView.REQUEST)
        candidate = next(PreparedDatasetStore.open_candidates(first.reference, construction))
        candidate_records = tuple(
            PreparedDatasetStore.open_candidate_records(
                first.reference, construction, candidate.candidate_id
            )
        )
        stored = "\n".join(
            json.dumps(record_to_obj(item), sort_keys=True)
            for item in PreparedDatasetStore.open_records(first.reference)
        )
    finally:
        first_scope.release()
        second_scope.release()
    assert candidate.candidate_id == "production-id"
    assert len(candidate_records) == 1
    assert candidate_records[0].source_request_id == "production-id"
    assert "private-tenant" not in stored
    assert "trace_header_names" in stored
    assert "trace_header_digests" in stored


@pytest.mark.asyncio
async def test_trace_envelope_omits_echoed_body_but_keeps_effective_config(
    tmp_path, caplog, monkeypatch
) -> None:
    path = tmp_path / "trace.jsonl"
    path.write_text(json.dumps(_row()) + "\n", encoding="utf-8")
    result_db = tmp_path / "results.db"
    observed = []
    monkeypatch.setenv("PERF_TARGET_API_KEY", "configured-api-secret")

    async with _echoing_error_server(observed) as base_url:
        config = configured_benchmark(
            target=TargetConfig(
                base_url=base_url,
                model="configured-model",
                extra_headers={"X-Tenant": "configured-tenant-secret"},
                protocol={"kind": "openai-chat", "stream": False},
            ),
            dataset=dataset_plugin('production-trace-dataset', 
                path=path,
                                work_dir=tmp_path / "work",
                settings={
                    "body_allowlist": ("temperature",),
                    "header_allowlist": ("x-tenant",),
                    "hmac_key": "trace-hmac-secret",
                },
            ),
            trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
            warmup=DisabledWarmupPluginConfig(),
            results=ResultsConfig(database=result_db, reporters=()),
        )
        await run_benchmark(config)

    assert observed[0][0]["model"] == "trace-model"
    assert observed[0][0]["temperature"] == 0.2
    assert observed[0][1] == "configured-tenant-secret"
    with sqlite3.connect(result_db) as connection:
        result_dump = "\n".join(connection.iterdump())
    for omitted in ("private prompt", "private-tenant"):
        assert omitted not in result_dump
        assert omitted not in caplog.text
    assert "configured-tenant-secret" not in result_dump
    assert "configured-tenant-secret" not in caplog.text
    assert "trace-hmac-secret" not in result_dump
    assert "trace-hmac-secret" not in caplog.text
    assert "configured-api-secret" not in result_dump
    assert "configured-api-secret" not in caplog.text
