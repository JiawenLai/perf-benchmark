from __future__ import annotations

import json
from dataclasses import dataclass

import pytest

from perf_benchmark.datasets.preparation.loaders import (
    AcquiredDataset,
    LoaderError,
    LoaderErrorKind,
    LoaderResolutionChain,
    PhysicalBatch,
    PhysicalRecord,
)


@dataclass
class _Stage:
    name: str
    outcome: object
    calls: list[str]

    def acquire(self, locator: str) -> AcquiredDataset:
        self.calls.append(self.name)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def _acquired(provider: str) -> AcquiredDataset:
    return AcquiredDataset(
        provider=provider,
        resolved_revision="revision-1",
        batches=(PhysicalBatch((PhysicalRecord(f"{provider}:1", 0, {"id": "one"}),)),),
    )


def test_resolution_chain_advances_only_for_unavailable_or_not_found():
    calls: list[str] = []
    chain = LoaderResolutionChain(
        (
            _Stage("local", LoaderError("miss", kind=LoaderErrorKind.NOT_FOUND), calls),
            _Stage("huggingface", LoaderError("sdk missing", kind=LoaderErrorKind.UNAVAILABLE), calls),
            _Stage("modelscope", _acquired("modelscope"), calls),
        )
    )

    acquired = chain.acquire("owner/name")

    assert acquired.provider == "modelscope"
    assert calls == ["local", "huggingface", "modelscope"]


def test_resolution_chain_stops_on_recognized_terminal_failure():
    calls: list[str] = []
    chain = LoaderResolutionChain(
        (
            _Stage("local", LoaderError("miss", kind=LoaderErrorKind.NOT_FOUND), calls),
            _Stage("huggingface", LoaderError("integrity", kind=LoaderErrorKind.TERMINAL), calls),
            _Stage("modelscope", _acquired("modelscope"), calls),
        )
    )

    with pytest.raises(LoaderError, match="integrity"):
        chain.acquire("owner/name")

    assert calls == ["local", "huggingface"]


def test_default_resolution_chain_prefers_existing_local_resource(tmp_path):
    source = tmp_path / "rows.jsonl"
    source.write_text(json.dumps({"id": "local"}) + "\n", encoding="utf-8")

    acquired = LoaderResolutionChain.default().acquire(str(source))

    assert acquired.provider == "local"
    assert [record.value for batch in acquired.batches for record in batch.records] == [
        {"id": "local"}
    ]


def test_default_resolution_chain_rejects_invalid_explicit_local_path():
    with pytest.raises(LoaderError) as error:
        LoaderResolutionChain.default().acquire("./missing/rows.jsonl")

    assert error.value.kind is LoaderErrorKind.TERMINAL
