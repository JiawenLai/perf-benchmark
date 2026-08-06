import hashlib
import asyncio
import copy
import json
import os
import shutil
from types import MappingProxyType, SimpleNamespace

import pytest

from perf_benchmark.core.errors import (
    AcquisitionAttempt,
    DatasetPreparationError,
    DatasetStorageLimitError as CanonicalDatasetStorageLimitError,
    PersistenceError,
    ResourceAcquisitionError,
    ResourceAttemptsError,
    SSEFramingError,
)
from perf_benchmark.datasets.io.readers import DatasetReadError
from perf_benchmark.datasets.pipeline import DatasetStorageLimitError
from perf_benchmark.protocols.http import HttpResponseChunk
from perf_benchmark.protocols.http import ProtocolDecodeError
from perf_benchmark.protocols.openai_chat import OpenAIChatDecoder
from perf_benchmark.protocols.openai_completions import OpenAICompletionDecoder
from perf_benchmark.protocols.sse import SSEFramer
from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.provenance import RunProvenance
from perf_benchmark.core.errors import LifecycleCleanupError, ResumeIdentityMismatchError
from perf_benchmark.core.provenance import canonical_hash
from perf_benchmark.core.resource_identity import ResolvedHubRevision
from perf_benchmark.resources.artifacts import (
    DownloadedArtifact,
    RuntimeArtifactAcquirer,
    RuntimeArtifactRequest,
)
from perf_benchmark.resources.datasets import acquire_dataset_artifact
from perf_benchmark.resources.tokenizers import acquire_tokenizer_artifact
from perf_benchmark.results.ingestion import ResultPersistenceError
from perf_benchmark.results.ingestion import PersistedFactIngestion, SchedulingExecution
from perf_benchmark.results.schema import ResultDatabase


def test_canonical_error_facts_are_immutable_complete_and_chained():
    cause = RuntimeError("third-party detail")
    error = ResourceAcquisitionError(
        code="download_failed",
        stage="download",
        retryable=True,
        fallback="next-hub",
        context={
            "resource_id": "org/model",
            "authorization": "Bearer do-not-persist",
            "nested": {
                "api_key": "do-not-persist",
                "access_token": "do-not-persist",
                "credentials": "do-not-persist",
                "request_body": "do-not-persist",
                "response_content": "do-not-persist",
                "revision": "abc123",
            },
        },
        cause=cause,
    )

    assert error.code == "download_failed"
    assert error.stage == "download"
    assert error.retryable is True
    assert error.fallback == "next-hub"
    assert error.context == {
        "resource_id": "org/model",
        "authorization": "Bearer do-not-persist",
        "nested": {
            "api_key": "do-not-persist",
            "access_token": "do-not-persist",
            "credentials": "do-not-persist",
            "request_body": "do-not-persist",
            "response_content": "do-not-persist",
            "revision": "abc123",
        },
    }
    assert isinstance(error.context, MappingProxyType)
    assert isinstance(error.context["nested"], MappingProxyType)
    assert error.__cause__ is cause


def test_acquisition_attempts_are_ordered_complete_machine_facts():
    error = ResourceAttemptsError(
        (
            AcquisitionAttempt(
                "huggingface",
                "revision",
                "resource_revision_error",
                "next-hub",
                {"token": "do-not-persist", "requested_revision": "main"},
            ),
            AcquisitionAttempt(
                "modelscope",
                "download",
                "resource_acquisition_error",
                None,
                {"resource_id": "org/model"},
            ),
        )
    )

    assert [attempt["hub"] for attempt in error.context["attempts"]] == [
        "huggingface",
        "modelscope",
    ]
    assert error.attempts[0].context["token"] == "do-not-persist"
    assert error.attempts[0].fallback == "next-hub"


def test_existing_named_errors_keep_legacy_and_canonical_classification():
    assert isinstance(DatasetReadError("bad row"), DatasetPreparationError)
    assert isinstance(
        DatasetStorageLimitError("full"), CanonicalDatasetStorageLimitError
    )
    assert isinstance(ResultPersistenceError("write failed"), PersistenceError)
    assert isinstance(DatasetReadError("bad row"), ValueError)
    assert isinstance(ResultPersistenceError("write failed"), RuntimeError)


def test_sse_framer_preserves_event_data_and_offsets_across_fragments():
    framer = SSEFramer()
    assert framer.feed(HttpResponseChunk(b"event: message\r\ndata: {\"a\":", 3)) == ()
    frames = framer.feed(HttpResponseChunk(b"1}\r\ndata: line-2\r\n\r\n", 7))
    assert frames[0].event == "message"
    assert frames[0].data == b'{"a":1}\nline-2'
    assert frames[0].received_offset_ns == 7


def test_sse_framer_accepts_comments_and_mixed_line_endings():
    framer = SSEFramer()

    frames = framer.feed(
        HttpResponseChunk(
            b': keepalive\rdata: {\r\ndata: "value": 1}\n\r\nevent: done\r\r',
            17,
        )
    )

    assert frames == (
        type(frames[0])(None, b'{\n"value": 1}', 17),
        type(frames[0])("done", b"", 17),
    )


def test_sse_framer_rejects_incomplete_frame():
    framer = SSEFramer()
    framer.feed(HttpResponseChunk(b"data: partial", 1))
    with pytest.raises(SSEFramingError) as raised:
        framer.finish(2)
    assert raised.value.code == "sse_framing_error"


def test_chat_adapter_preserves_protocol_decode_error_for_incomplete_framing():
    decoder = OpenAIChatDecoder(stream=True)
    decoder.feed(HttpResponseChunk(b"data: partial", 1))

    with pytest.raises(ProtocolDecodeError) as raised:
        decoder.finish(2)

    assert isinstance(raised.value.__cause__, SSEFramingError)


def test_completions_adapter_uses_shared_multiline_framing_and_done_semantics():
    decoder = OpenAICompletionDecoder(stream=True)

    events = decoder.feed(
        HttpResponseChunk(
            b'data: {\r\ndata: "choices":[{"text":"ok"}]}\r\n\r\nevent: done\n\n',
            23,
        )
    )

    assert [event.offset_ns for event in events] == [23, 23, 23]
    assert decoder.finish(24) == []

class _ArtifactAdapter:
    kind = "tokenizer"
    policy_version = "test-v1"

    def __init__(self):
        self.downloads = 0

    def resolve(self, hub, request):
        if hub != "good":
            raise RuntimeError("private upstream failure")
        return ResolvedHubRevision(request.requested_revision, "abcdef0123456789")

    def identity(self, request, evidence):
        return {"format": "test", "resolved_revision": evidence.resolved_revision}

    def download(self, hub, request, evidence, destination):
        self.downloads += 1
        (destination / "tokenizer.json").write_text("{}", encoding="utf-8")
        return DownloadedArtifact(destination, evidence.resolved_revision)

    def verify(self, attempt_root, artifact_root):
        payload = (artifact_root / "tokenizer.json").read_bytes()
        return hashlib.sha256(payload).hexdigest()

    def consumption_path(self, published_root):
        return published_root


def test_artifact_acquirer_falls_back_reuses_cache_and_returns_receipt(tmp_path):
    request = RuntimeArtifactRequest(
        "tokenizer", "org/model", "main", ("bad", "good"), tmp_path / "cache"
    )
    adapter = _ArtifactAdapter()
    acquirer = RuntimeArtifactAcquirer(adapter)

    first = acquirer.acquire(request)
    second = acquirer.acquire(request)

    assert first.hub == second.hub == "good"
    assert first.resolved_revision == "abcdef0123456789"
    assert first.content_fingerprint == second.content_fingerprint
    assert first.path == second.path
    assert first.reused is False
    assert second.reused is True
    assert adapter.downloads == 1
    assert [attempt.hub for attempt in first.attempts] == ["bad"]


def test_artifact_cache_reuse_selects_generation_deterministically(tmp_path):
    request = RuntimeArtifactRequest(
        "tokenizer", "org/model", "main", ("good",), tmp_path / "cache"
    )
    acquirer = RuntimeArtifactAcquirer(_ArtifactAdapter())
    first = acquirer.acquire(request)
    generations = first.path.parent
    for index in range(128):
        shutil.copytree(first.path, generations / f"{index:04}-generation")

    reused = acquirer.acquire(request)

    assert reused.path == generations / "0000-generation"


def test_artifact_attempts_use_canonical_stage_codes(tmp_path, monkeypatch):
    request = RuntimeArtifactRequest(
        "tokenizer", "org/model", "main", ("good",), tmp_path / "cache"
    )
    monkeypatch.setattr(os, "replace", lambda *_args: (_ for _ in ()).throw(OSError()))

    with pytest.raises(ResourceAttemptsError) as raised:
        RuntimeArtifactAcquirer(_ArtifactAdapter()).acquire(request)

    assert raised.value.attempts[0].code == "resource_publication_error"


def test_artifact_acquirer_reports_ordered_attempts(tmp_path):
    request = RuntimeArtifactRequest(
        "tokenizer", "org/data", "deadbeef", ("one", "two"), tmp_path / "cache"
    )
    with pytest.raises(ResourceAttemptsError) as raised:
        RuntimeArtifactAcquirer(_ArtifactAdapter()).acquire(request)
    assert [attempt["hub"] for attempt in raised.value.context["attempts"]] == ["one", "two"]


def test_artifact_acquirer_falls_back_when_identity_fails(tmp_path):
    class IdentityFailure(_ArtifactAdapter):
        def identity(self, request, evidence):
            if evidence.resolved_revision == "abcdef0123456789":
                raise RuntimeError("identity unavailable")
            return super().identity(request, evidence)

    request = RuntimeArtifactRequest(
        "tokenizer", "org/data", "main", ("bad", "good"), tmp_path / "cache"
    )
    with pytest.raises(ResourceAttemptsError) as raised:
        RuntimeArtifactAcquirer(IdentityFailure()).acquire(request)
    assert [attempt.stage for attempt in raised.value.attempts] == ["resolve", "identity"]


def test_artifact_acquirer_rejects_non_commit_revision_before_download(tmp_path):
    class MutableThenImmutable(_ArtifactAdapter):
        def __init__(self):
            super().__init__()
            self.resolved_hubs = []

        def resolve(self, hub, request):
            self.resolved_hubs.append(hub)
            resolved = "latest-2" if hub == "mutable" else "0123456789abcdef"
            return ResolvedHubRevision(request.requested_revision, resolved)

    adapter = MutableThenImmutable()
    request = RuntimeArtifactRequest(
        "tokenizer", "org/model", "main", ("mutable", "immutable"), tmp_path / "cache"
    )

    receipt = RuntimeArtifactAcquirer(adapter).acquire(request)

    assert adapter.resolved_hubs == ["mutable", "immutable"]
    assert receipt.resolved_revision == "0123456789abcdef"
    assert adapter.downloads == 1
    assert [(attempt.hub, attempt.stage) for attempt in receipt.attempts] == [
        ("mutable", "resolve")
    ]


def test_default_runtime_artifact_caches_are_outside_bundled_repository(
    tmp_path, monkeypatch
):
    requests = []
    monkeypatch.delenv("PERF_RESOURCE_CACHE", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "user-cache"))
    monkeypatch.setattr(
        RuntimeArtifactAcquirer,
        "acquire",
        lambda _self, request: requests.append(request) or request,
    )

    acquire_dataset_artifact(
        {
            "dataset": "org/data",
            "revision": "main",
            "split": "train",
        }
    )
    acquire_tokenizer_artifact(
        SimpleNamespace(
            cache_dir=None,
            revision="main",
            hub_priority=("huggingface",),
            trust_remote_code=False,
        ),
        "org/model",
    )

    assert [request.cache_root for request in requests] == [
        tmp_path / "user-cache" / "perf-benchmark" / "resources" / "datasets",
        tmp_path / "user-cache" / "perf-benchmark" / "resources" / "tokenizers",
    ]
    assert all("repository" not in request.cache_root.parts for request in requests)

def test_provenance_identity_ignores_display_facts_and_rejects_changes():
    left = RunProvenance({"snapshot_id": "s", "metadata": {"label": "a"}})
    right = RunProvenance({"metadata": {"label": "b"}, "snapshot_id": "s"})
    left.assert_resume_compatible(right)
    with pytest.raises(ResumeIdentityMismatchError):
        left.assert_resume_compatible(RunProvenance({"snapshot_id": "x"}))


def test_canonical_hash_preserves_v5_non_ascii_encoding():
    value = {"dataset": "数据.jsonl"}
    expected = hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()

    assert canonical_hash(value) == expected


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("execution_config_hash", "other-config"),
        ("snapshot_id", "other-snapshot"),
        ("component_graph_hash", "other-graph"),
        ("trial_plugins", [{"name": "other"}]),
        ("scheduling_contract_version", "other-scheduling"),
        ("projection_contract_version", "other-projection"),
        ("projection_formula_version", "other-formula"),
        ("runtime", {"tool_version": "other-tool"}),
    ),
)
def test_provenance_identity_rejects_every_load_bearing_contract_change(field, value):
    base = {
        "execution_config_hash": "config",
        "snapshot_id": "snapshot",
        "dataset": {
            "source_hash": "source",
            "reader_name": "jsonl",
            "adapter_name": "messages",
            "builder_name": "independent",
            "plugin_versions": ["1"],
            "plugin_bindings": [],
            "raw_count": 1,
            "unit_count": 1,
        },
        "selection": {
            "selection": {
                "config_json": "{}",
                "selected_count": 1,
                "selected_ids_hash": "ids",
                "plugin_bindings": [],
            }
        },
        "component_graph_hash": "graph",
        "trial_plugins": [],
        "runtime": {"tool_version": "tool"},
        "scheduling_contract_version": "scheduling",
        "projection_contract_version": "projection",
        "projection_formula_version": "formula",
    }
    changed = copy.deepcopy(base)
    changed[field] = value

    with pytest.raises(ResumeIdentityMismatchError):
        RunProvenance(base).assert_resume_compatible(RunProvenance(changed))


def test_provenance_identity_orders_nested_selection_bindings_canonically():
    base = {
        "selection": {
            "a": {"config_json": "{}", "selected_count": 1, "selected_ids_hash": "ids", "plugin_bindings": {"x": 1}},
            "b": {"config_json": "{}", "selected_count": 1, "selected_ids_hash": "ids", "plugin_bindings": {"x": 2}},
        }
    }
    reversed_facts = {"selection": dict(reversed(tuple(base["selection"].items())))}
    assert RunProvenance(base).identity_hash() == RunProvenance(reversed_facts).identity_hash()


def test_provenance_append_preserves_allocation_scheduling_order_in_sqlite(tmp_path):
    database = ResultDatabase(tmp_path / "provenance.db")
    ingestion = PersistedFactIngestion(database)
    manifest = {
        "execution_config_hash": "config",
        "snapshot_id": "snapshot",
        "runtime": {"tool_version": "tool"},
        "scheduling_contract_version": "scheduling",
        "projection_contract_version": "projection",
        "projection_formula_version": "formula",
    }
    ingestion.begin_run("run", effective_config={}, manifest=manifest)
    selection = {
        "selection_id": "selection",
        "allocation_hash": "allocation",
        "warmup": {"count": 1},
        "measured": {"count": 2},
    }
    ingestion.begin_trial(
        "trial", "run", workload_kind="fixed-concurrency", config={}, selection=selection
    )
    ingestion.record_trial_scheduling(
        "run",
        "trial",
        execution=SchedulingExecution.REQUEST_WARMUP,
        policy_manifest={"policy": "warmup"},
    )
    ingestion.record_trial_scheduling(
        "run",
        "trial",
        execution=SchedulingExecution.MEASURED,
        policy_manifest={"policy": "measured"},
    )

    with database.connect() as connection:
        persisted = RunProvenance(
            json.loads(
                connection.execute(
                    "SELECT manifest_json FROM runs WHERE run_id='run'"
                ).fetchone()[0]
            )
        )

    facts = persisted.persistence_facts()
    assert facts["allocation"]["trial"] == selection
    assert facts["scheduling"]["trial"]["warmup"] == [
        {"kind": "request", "policy": "warmup"}
    ]
    assert facts["scheduling"]["trial"]["measured"] == {"policy": "measured"}
    persisted.assert_resume_compatible(RunProvenance(manifest))

def test_prepared_dataset_scope_cleanup_is_idempotent_and_typed():
    calls = 0

    def cleanup():
        nonlocal calls
        calls += 1
        raise RuntimeError("cleanup")

    scope = PreparedDatasetScope(object(), cleanup)
    with pytest.raises(LifecycleCleanupError):
        scope.release()
    scope.release()
    assert calls == 1


def test_prepared_dataset_scope_preserves_primary_error_and_attaches_cleanup():
    def cleanup():
        raise RuntimeError("cleanup secret")

    scope = PreparedDatasetScope(object(), cleanup)

    with pytest.raises(ValueError, match="primary") as raised:
        with scope:
            raise ValueError("primary")

    assert scope.released is True
    assert isinstance(scope.cleanup_error, LifecycleCleanupError)
    assert isinstance(scope.cleanup_error.__cause__, RuntimeError)
    assert raised.value.__notes__ == ["prepared dataset cleanup failed: RuntimeError"]


def test_prepared_dataset_scope_attaches_cleanup_without_exception_notes():
    class Python310Error(ValueError):
        add_note = None

    scope = PreparedDatasetScope(
        object(), lambda: (_ for _ in ()).throw(RuntimeError("cleanup"))
    )

    with pytest.raises(Python310Error) as raised:
        with scope:
            raise Python310Error("primary")

    assert raised.value.__context__ is scope.cleanup_error


def test_prepared_dataset_scope_releases_on_cancellation():
    released = False

    def cleanup():
        nonlocal released
        released = True

    with pytest.raises(asyncio.CancelledError):
        with PreparedDatasetScope(object(), cleanup):
            raise asyncio.CancelledError

    assert released is True
