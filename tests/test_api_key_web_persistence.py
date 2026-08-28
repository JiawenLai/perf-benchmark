from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.application.hosts.web_dashboard import WebRunManager, _definition_envelope
from perf_benchmark.config.benchmark_definition import BenchmarkDefinition
from perf_benchmark.core.diagnostics import sanitize_persisted


def _definition_with_secrets(tmp_path: Path) -> dict[str, object]:
    return {
        "benchmark": {
            "fact_store": {"database": str(tmp_path / "results.db")},
        },
        "activations": [
            {
                "name": "corpus",
                "plugin": "openai-messages-dataset",
                "config": {
                    "path": str(tmp_path / "data.jsonl"),
                    "work_dir": str(tmp_path / "work"),
                },
            },
            {"name": "selection", "plugin": "selection"},
            {
                "name": "load",
                "plugin": "fixed-concurrency",
                "config": {"concurrency": 1, "measured_candidates_count": 1},
            },
            {
                "name": "api",
                "plugin": "openai-chat",
                "config": {
                    "base_url": "http://127.0.0.1:9",
                    "model": "model",
                    "extra_headers": {
                        "Authorization": "Bearer super-secret-token",
                        "X-Api-Key": "runtime-key-value",
                    },
                },
            },
        ],
    }


def test_definition_envelope_keeps_header_names_without_values(tmp_path: Path) -> None:
    definition = BenchmarkDefinition.model_validate(_definition_with_secrets(tmp_path))
    envelope, runtime_headers = _definition_envelope(definition)

    persisted = json.dumps(envelope)
    assert "super-secret-token" not in persisted
    assert "runtime-key-value" not in persisted
    assert "Bearer" not in persisted

    api_config = envelope["definition"]["activations"][3]["config"]
    assert "extra_headers" not in api_config
    assert api_config["extra_header_names"] == ["Authorization", "X-Api-Key"]
    assert envelope["runtime"]["extra_header_names"]["api"] == [
        "Authorization",
        "X-Api-Key",
    ]
    assert runtime_headers["api"]["Authorization"] == "Bearer super-secret-token"
    assert runtime_headers["api"]["X-Api-Key"] == "runtime-key-value"
    assert "super-secret-token" not in json.dumps(sanitize_persisted(envelope))


@pytest.mark.asyncio
async def test_web_manager_persists_secret_free_definition_and_injects_worker_env(
    tmp_path: Path,
) -> None:
    state = tmp_path / "state"
    state.mkdir()
    (state / "data.jsonl").write_text(
        json.dumps({"id": "one", "messages": [{"role": "user", "content": "hi"}]}) + "\n",
        encoding="utf-8",
    )

    class Supervisor:
        def __init__(self) -> None:
            self.env: dict[str, str] = {}

        async def start(self, _run_id, _command, *, env=None):
            self.env = dict(env or {})

        async def wait(self, _run_id):
            return 0

    supervisor = Supervisor()
    manager = WebRunManager(state, supervisor=supervisor)
    record = await manager.create(
        {"runtime": "python", "config": _definition_with_secrets(state)}
    )
    config_path = state / f"{record.run_id}.config.json"
    envelope = json.loads(config_path.read_text(encoding="utf-8"))
    text = config_path.read_text(encoding="utf-8")

    assert "super-secret-token" not in text
    assert "runtime-key-value" not in text
    api = next(item for item in envelope["definition"]["activations"] if item["name"] == "api")
    assert "extra_headers" not in api["config"]
    assert api["config"]["extra_header_names"] == ["Authorization", "X-Api-Key"]
    assert envelope["runtime"]["extra_header_names"]["api"] == [
        "Authorization",
        "X-Api-Key",
    ]

    runtime_headers = json.loads(supervisor.env["PERF_RUN_EXTRA_HEADERS_JSON"])
    assert runtime_headers["api"]["Authorization"] == "Bearer super-secret-token"
    assert runtime_headers["api"]["X-Api-Key"] == "runtime-key-value"