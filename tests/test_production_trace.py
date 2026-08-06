from __future__ import annotations

import json
import sqlite3
from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from perf_benchmark.application import run_benchmark
from perf_benchmark.application.dataset_assembly import resolve_dataset_assembly_plan
from perf_benchmark.config import (
    DatasetConfig,
    DisabledWarmupPluginConfig,
    EffectiveConfig,
    FixedConcurrencyConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.datasets.adapters.production_trace import ProductionTraceNormalizer
from perf_benchmark.datasets.io.readers import RawRecord
from perf_benchmark.datasets.io.production_trace import ProductionTraceReader
from perf_benchmark.protocols.openai_chat import OpenAIChatClient, OpenAIChatEncoder, OpenAIChatTarget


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


def _normalizer(**updates) -> ProductionTraceNormalizer:
    values = {
        "body_allowlist": ("temperature",),
        "header_allowlist": ("x-tenant",),
        "max_record_bytes": 4096,
        "hmac_key": "local-test-key",
    }
    values.update(updates)
    return ProductionTraceNormalizer(**values)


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
    return RawRecord(value, "trace.jsonl:1")


def test_trace_normalization_redacts_values_and_hashes_headers() -> None:
    result = _normalizer().normalize(_row())

    assert result.source_request_id == "production-id"
    assert result.expected_output_tokens == 17
    assert result.metadata["trace_header_names"] == ("x-tenant",)
    assert "trace_headers" not in result.metadata
    assert "private-tenant" not in json.dumps(dict(result.metadata))
    assert "private-tenant" not in result.metadata["trace_header_digests"]["x-tenant"]
    assert result.metadata["trace_body_overrides"] == {"temperature": 0.2}
    assert result.metadata["trace_model"] == "trace-model"


def test_trace_rejects_unknown_body_headers_authorization_and_oversize() -> None:
    unknown = _row()
    unknown.value["request_body"]["seed"] = 1
    with pytest.raises(ValueError, match="not allowlisted"):
        _normalizer().normalize(unknown)

    authorization = _row(headers={"Authorization": "secret"})
    with pytest.raises(ValueError, match="reserved fields.*authorization"):
        _normalizer(header_allowlist=("authorization",)).normalize(authorization)

    with pytest.raises(ValueError, match="exceeds max_record_bytes"):
        _normalizer(max_record_bytes=20).normalize(_row())


@pytest.mark.parametrize(
    "header",
    (
        "Authorization", "Proxy-Authorization", "Cookie", "Set-Cookie",
        "Content-Type", "Content-Length", "Connection", "Keep-Alive",
        "Proxy-Authenticate", "TE", "Trailer", "Transfer-Encoding", "Upgrade",
    ),
)
def test_trace_reserved_headers_are_rejected_without_values(header: str) -> None:
    secret = "captured-header-secret"
    with pytest.raises(ValueError) as raised:
        _normalizer(header_allowlist=(header.swapcase(),)).normalize(
            _row(headers={header: secret})
        )

    message = str(raised.value)
    assert header.lower() in message.lower()
    assert secret not in message


def test_trace_rejects_duplicate_normalized_header_names_without_values() -> None:
    secret = "duplicate-header-secret"
    with pytest.raises(ValueError, match="duplicate normalized header") as raised:
        _normalizer().normalize(
            _row(headers={"X-Tenant": secret, "x-tenant": "second-secret"})
        )

    assert secret not in str(raised.value)
    assert "second-secret" not in str(raised.value)


def test_trace_overrides_are_applied_before_target_middleware() -> None:
    normalized = _normalizer().normalize(_row())
    spec = RequestSpec(
        "run", "trial", "request", "attempt", normalized.source_request_id,
        None, None, normalized.input, normalized.expected_output_tokens,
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


def test_trace_plugin_manifest_has_policy_and_key_fingerprint_not_secret(tmp_path) -> None:
    (tmp_path / "trace.jsonl").write_text("{}\n", encoding="utf-8")
    dataset = DatasetConfig(
        path=tmp_path / "trace.jsonl",
        normalizer={"kind": "production-trace"},
        work_dir=tmp_path / "work",
        trace_body_allowlist=("temperature",),
        trace_header_allowlist=("x-tenant",),
        trace_hmac_key="manifest-secret",
    )
    plan = resolve_dataset_assembly_plan(dataset, FixedConcurrencyConfig(concurrency=1))
    manifest = json.dumps(plan.normalizer.as_dict(), sort_keys=True)

    assert "trace-envelope-v1" in manifest
    assert "manifest-secret" not in manifest
    assert "hmac_key_fingerprint" in manifest
    assert plan.reader.name == "production-trace"


def test_trace_reader_rejects_oversize_before_json_parsing(tmp_path) -> None:
    path = tmp_path / "oversize.jsonl"
    path.write_bytes(b'{"value":"' + b"x" * 100 + b'"}\n')
    with pytest.raises(ValueError, match="before JSON parsing"):
        tuple(ProductionTraceReader(32).read(path))


def test_trace_reader_is_lazy_and_does_not_preload_later_records(tmp_path) -> None:
    path = tmp_path / "lazy.jsonl"
    path.write_bytes(b'{"request_id":"first"}\n' + b"x" * 100 + b"\n")
    records = iter(ProductionTraceReader(32).read(path))

    assert next(records).value == {"request_id": "first"}
    with pytest.raises(ValueError, match="before JSON parsing"):
        next(records)


def test_trace_normalizer_selects_bounded_trace_reader(tmp_path) -> None:
    dataset = DatasetConfig(
        path=tmp_path / "trace.jsonl",
        normalizer={"kind": "production-trace"},
        work_dir=tmp_path / "work",
        trace_hmac_key="secret",
    )
    plan = resolve_dataset_assembly_plan(dataset, FixedConcurrencyConfig(concurrency=1))
    assert plan.reader.name == "production-trace"


def test_prepared_trace_redacts_header_values_and_cache_identity_is_stable(tmp_path) -> None:
    path = tmp_path / "trace.jsonl"
    path.write_text(json.dumps(_row().value) + "\n", encoding="utf-8")
    dataset = DatasetConfig(
        path=path,
        normalizer={"kind": "production-trace"},
        work_dir=tmp_path / "work",
        trace_body_allowlist=("temperature",),
        trace_header_allowlist=("x-tenant",),
        trace_hmac_key="stable-key",
    )
    plan = resolve_dataset_assembly_plan(dataset, FixedConcurrencyConfig(concurrency=1))
    from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
    from perf_benchmark.datasets.pipeline.composition import build_dataset_components

    components = build_dataset_components(plan)
    pipeline = DatasetPipeline(
        components.reader,
        components.normalizer,
        components.builder,
        plugin_bindings=components.bindings,
    )
    first = pipeline.prepare(path, DatasetPrepareConfig(work_dir=dataset.work_dir))
    second = pipeline.prepare(path, DatasetPrepareConfig(work_dir=dataset.work_dir))

    assert first.snapshot_id == second.snapshot_id
    assert first.manifest.diagnostics.data_plane == "arrow-record-batch"
    with sqlite3.connect(first.store_uri) as connection:
        stored = "\n".join(
            str(value)
            for row in connection.execute(
                "SELECT request_json, metadata_json FROM workload_units"
            )
            for value in row
            if value is not None
        )
    assert "private-tenant" not in stored
    assert "trace_header_names" in stored
    assert "trace_header_digests" in stored


@pytest.mark.asyncio
async def test_trace_envelope_omits_echoed_body_but_keeps_effective_config(
    tmp_path, caplog, monkeypatch
) -> None:
    path = tmp_path / "trace.jsonl"
    path.write_text(json.dumps(_row().value) + "\n", encoding="utf-8")
    result_db = tmp_path / "results.db"
    observed = []
    monkeypatch.setenv("PERF_TARGET_API_KEY", "configured-api-secret")

    async with _echoing_error_server(observed) as base_url:
        config = EffectiveConfig(
            target=TargetConfig(
                base_url=base_url,
                model="configured-model",
                extra_headers={"X-Tenant": "configured-tenant-secret"},
                protocol={"kind": "openai-chat", "stream": False},
            ),
            dataset=DatasetConfig(
                path=path,
                normalizer={"kind": "production-trace"},
                work_dir=tmp_path / "work",
                trace_body_allowlist=("temperature",),
                trace_header_allowlist=("x-tenant",),
                trace_hmac_key="trace-hmac-secret",
            ),
            workload=FixedConcurrencyConfig(concurrency=1),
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
    for configured in ("configured-tenant-secret", "trace-hmac-secret"):
        assert configured in result_dump
        assert configured not in caplog.text
    assert "configured-api-secret" not in result_dump
    assert "configured-api-secret" not in caplog.text
    assert "response body redacted by trace-envelope-v1" in result_dump
