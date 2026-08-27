from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from perf_benchmark.datasets.preparation.loaders import DatasetLoader, LoaderError


def _openai(request_id: str = "one") -> dict[str, object]:
    return {
        "id": request_id,
        "messages": [{"role": "user", "content": "hello"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        "token_name": "provider-user",
        "created": "2026-01-01T00:00:00Z",
    }


def test_pinned_huggingface_locator_streams_through_official_sdk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, object]] = []

    def dataset_info(*, repo_id, revision=None):
        calls.append(("info", (repo_id, revision)))
        return SimpleNamespace(sha=revision)

    def load_dataset(repository, **options):
        calls.append(("load", (repository, options)))
        return iter((_openai("remote-1"),))

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(HfApi=type("Api", (), {"dataset_info": dataset_info})))
    monkeypatch.setitem(
        sys.modules,
        "datasets",
        SimpleNamespace(__version__="5.0-test", load_dataset=load_dataset),
    )
    loader = DatasetLoader()
    batches = tuple(loader.load("hf://owner/name@deadbeef"))
    assert sum(len(batch.records) for batch in batches) == 1
    assert loader.last_acquired is not None
    assert loader.last_acquired.provider == "huggingface"
    assert loader.last_acquired.resolved_revision == "deadbeef"

    assert calls == [("load", ("owner/name", {"revision": "deadbeef", "split": "train", "streaming": True}))]


def test_huggingface_locator_honors_configured_split(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, object]] = []

    def load_dataset(repository, **options):
        calls.append(("load", (repository, options)))
        return iter((_openai("remote-1"),))

    monkeypatch.setitem(
        sys.modules,
        "datasets",
        SimpleNamespace(load_dataset=load_dataset),
    )
    loader = DatasetLoader(split="test")
    batches = tuple(loader.load("hf://owner/name@deadbeef"))
    assert sum(len(batch.records) for batch in batches) == 1
    assert calls == [
        ("load", ("owner/name", {"revision": "deadbeef", "split": "test", "streaming": True}))
    ]


def test_explicit_huggingface_failure_is_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    modelscope_calls: list[str] = []

    def fail_huggingface(*_args, **_kwargs):
        raise ConnectionError("huggingface unavailable")

    class MsDataset:
        @staticmethod
        def load(repository, **_options):
            modelscope_calls.append(repository)
            return iter((_openai(),))

    monkeypatch.setitem(sys.modules, "datasets", SimpleNamespace(load_dataset=fail_huggingface))
    monkeypatch.setitem(
        sys.modules,
        "modelscope.msdatasets",
        SimpleNamespace(MsDataset=MsDataset),
    )

    with pytest.raises(LoaderError, match="HuggingFace"):
        tuple(DatasetLoader().load("hf://owner/name@deadbeef"))
    assert modelscope_calls == []


def test_automatic_provider_selection_advances_only_for_unavailable_huggingface(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    modelscope_calls: list[str] = []

    class MsDataset:
        @staticmethod
        def load(repository, **_options):
            modelscope_calls.append(repository)
            return iter((_openai(),))

    monkeypatch.setitem(
        sys.modules,
        "modelscope.msdatasets",
        SimpleNamespace(MsDataset=MsDataset),
    )
    monkeypatch.setitem(
        sys.modules,
        "datasets",
        SimpleNamespace(load_dataset=lambda *_args, **_kwargs: (_ for _ in ()).throw(ConnectionError("offline"))),
    )

    batches = tuple(DatasetLoader().load("owner/name@deadbeef"))
    assert sum(len(batch.records) for batch in batches) == 1
    assert modelscope_calls == ["owner/name"]

    monkeypatch.setitem(
        sys.modules,
        "datasets",
        SimpleNamespace(load_dataset=lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("invalid dataset schema"))),
    )
    modelscope_calls.clear()
    with pytest.raises(LoaderError, match="HuggingFace"):
        tuple(DatasetLoader().load("owner/name@deadbeef"))
    assert modelscope_calls == []


def test_provider_arrow_iteration_is_host_byte_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, object]] = []
    row_count = 2048

    class Stream:
        def with_format(self, value):
            calls.append(("format", value))
            return self

        def __iter__(self):
            for index in range(row_count):
                yield {"id": index, "text": "x" * 4096}

        def iter(self, *, batch_size):
            raise AssertionError(
                f"provider must not materialize row-count batches: {batch_size}"
            )

    monkeypatch.setitem(
        sys.modules,
        "datasets",
        SimpleNamespace(load_dataset=lambda *_args, **_kwargs: Stream()),
    )
    loader = DatasetLoader(memory_bytes=8 * 1024 * 1024)

    batches = tuple(loader.load("hf://owner/name@deadbeef"))
    assert sum(len(batch.records) for batch in batches) == row_count
    assert loader.last_plan is not None
    assert loader.last_plan.provider_buffer_rows == 1
    assert len(batches) > 1
    assert all(
        batch.records.nbytes <= loader.last_plan.batch_bytes for batch in batches
    )
    assert calls == [("format", "arrow")]


def test_remote_locator_allows_omitted_revision(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, object]] = []

    def load_dataset(repository, **options):
        calls.append(("load", (repository, options)))
        return iter((_openai("remote-1"),))

    monkeypatch.setitem(
        sys.modules,
        "datasets",
        SimpleNamespace(load_dataset=load_dataset),
    )
    loader = DatasetLoader()
    batches = tuple(loader.load("hf://owner/name"))
    assert sum(len(batch.records) for batch in batches) == 1
    assert loader.last_acquired is not None
    assert loader.last_acquired.resolved_revision is None
    assert calls == [
        ("load", ("owner/name", {"split": "train", "streaming": True}))
    ]


def test_explicit_huggingface_failure_does_not_fall_back_to_modelscope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_huggingface(*_args, **_kwargs):
        raise RuntimeError("provider rejected the request")

    class MsDataset:
        @staticmethod
        def load(*_args, **_kwargs):
            raise AssertionError("explicit HuggingFace locators must not use ModelScope")

    monkeypatch.setitem(
        sys.modules,
        "datasets",
        SimpleNamespace(load_dataset=fail_huggingface),
    )
    monkeypatch.setitem(
        sys.modules,
        "modelscope.msdatasets",
        SimpleNamespace(MsDataset=MsDataset),
    )

    with pytest.raises(LoaderError, match="explicit HuggingFace"):
        tuple(DatasetLoader().load("hf://owner/name@deadbeef"))


def test_pinned_modelscope_locator_uses_official_sdk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "datasets", None)

    class MsDataset:
        @staticmethod
        def load(dataset, **options):
            assert dataset == "owner/name"
            assert options == {
                "revision": "fedcba",
                "split": "train",
                "use_streaming": True,
            }
            return iter((_openai(),))

    monkeypatch.setitem(
        sys.modules,
        "modelscope.msdatasets",
        SimpleNamespace(MsDataset=MsDataset),
    )
    loader = DatasetLoader()
    batches = tuple(loader.load("modelscope://owner/name@fedcba"))
    assert sum(len(batch.records) for batch in batches) == 1
    assert loader.last_acquired is not None
    assert loader.last_acquired.provider == "modelscope"
    assert loader.last_acquired.resolved_revision == "fedcba"
