from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import pytest

from perf_benchmark.config import EffectiveConfig
from perf_benchmark.plugin_contracts import WorkloadCompilation, private_component_manifest
from perf_benchmark.plugin_contracts import canonical_workload_from_trials


@pytest.fixture
def write_jsonl(tmp_path: Path):
    def _write(name: str, rows: Iterable[object]) -> Path:
        path = tmp_path / name
        conversation_ordinals: dict[str, int] = {}
        with path.open("w", encoding="utf-8") as stream:
            for index, row in enumerate(rows):
                if (
                    isinstance(row, dict)
                    and isinstance(row.get("messages"), list)
                    and not {"usage", "token_name", "created"}.intersection(row)
                ):
                    row = dict(row)
                    row.update(
                        usage={"prompt_tokens": 1, "completion_tokens": 1},
                        token_name="test-user",
                        created=datetime.fromtimestamp(index, tz=timezone.utc).isoformat(),
                    )
                    conversation = row.get("conversation_id")
                    if isinstance(conversation, str):
                        ordinal = conversation_ordinals.get(conversation, 0)
                        row.setdefault("sequence", ordinal)
                        conversation_ordinals[conversation] = ordinal + 1
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        return path

    return _write


@pytest.fixture
def openai_rows() -> list[dict]:
    return [
        {
            "id": "req-1",
            "token_name": "user-a",
            "created": "1970-01-01T00:16:40+00:00",
            "messages": [{"role": "user", "content": "one"}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 2},
        },
        {
            "id": "req-2",
            "token_name": "user-a",
            "created": "1970-01-01T00:16:42+00:00",
            "messages": [{"role": "user", "content": "two"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3},
        },
        {
            "id": "req-3",
            "token_name": "user-b",
            "created": "1970-01-01T00:16:41+00:00",
            "messages": [{"role": "user", "content": "three"}],
            "usage": {"prompt_tokens": 6, "completion_tokens": 4},
        },
    ]


@pytest.fixture(autouse=True)
def attach_explicit_test_workload_activation(monkeypatch):
    """Migrate direct EffectiveConfig tests onto the explicit Workload contract."""
    original_init = EffectiveConfig.__init__
    original_validate = EffectiveConfig.model_validate.__func__

    def attach(config):
        workload = canonical_workload_from_trials(config.trials)
        compilation = WorkloadCompilation(
            workload=workload,
            trials=config.trials,
            warmup=config.warmup,
            cancel=config.cancel,
            retry=config.retry,
            component_manifest=private_component_manifest(
                workload, config.trials, config.warmup
            ),
        )
        object.__setattr__(config, "_workload_compilation", compilation)
        config.attach_plugin_provenance(
            (
                {
                    "name": "test-workload",
                    "plugin": f"builtin/{workload.kind}",
                    "version": "1",
                    "provides": ("workload",),
                    "criticality": "required",
                },
            ),
            ({"contract": "workload", "activation": "test-workload"},),
        )

    def init(config, *args, **kwargs):
        original_init(config, *args, **kwargs)
        attach(config)

    def model_validate(cls, obj, *args, **kwargs):
        config = original_validate(cls, obj, *args, **kwargs)
        attach(config)
        return config

    monkeypatch.setattr(EffectiveConfig, "__init__", init)
    monkeypatch.setattr(EffectiveConfig, "model_validate", classmethod(model_validate))
