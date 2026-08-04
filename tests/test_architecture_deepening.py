import pytest

from perf_benchmark.core.errors import SSEFramingError
from perf_benchmark.protocols.http import HttpResponseChunk
from perf_benchmark.protocols.sse import SSEFramer
from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.provenance import RunProvenance
from perf_benchmark.resources import RuntimeArtifactAcquirer, RuntimeArtifactReceipt, RuntimeArtifactRequest
from perf_benchmark.core.errors import LifecycleCleanupError, ResourceAttemptsError, ResumeIdentityMismatchError


def test_sse_framer_preserves_event_data_and_offsets_across_fragments():
    framer = SSEFramer()
    assert framer.feed(HttpResponseChunk(b"event: message\r\ndata: {\"a\":", 3)) == ()
    frames = framer.feed(HttpResponseChunk(b"1}\r\ndata: line-2\r\n\r\n", 7))
    assert frames[0].event == "message"
    assert frames[0].data == b'{"a":1}\nline-2'
    assert frames[0].received_offset_ns == 7


def test_sse_framer_rejects_incomplete_frame():
    framer = SSEFramer()
    framer.feed(HttpResponseChunk(b"data: partial", 1))
    with pytest.raises(SSEFramingError) as raised:
        framer.finish(2)
    assert raised.value.code == "sse_framing_error"

def test_artifact_acquirer_falls_back_and_returns_receipt():
    request = RuntimeArtifactRequest("tokenizer", "org/model", "main", ("bad", "good"))
    def good(req, hub):
        return RuntimeArtifactReceipt(req.kind, req.resource_id, hub, req.requested_revision, "abc123", "sha", __import__("pathlib").Path("/tmp/artifact"))
    acquirer = RuntimeArtifactAcquirer({"good": good})
    receipt = acquirer.acquire(request)
    assert receipt.hub == "good" and receipt.resolved_revision == "abc123"

def test_artifact_acquirer_reports_ordered_attempts():
    request = RuntimeArtifactRequest("dataset", "org/data", "deadbeef", ("one", "two"))
    with pytest.raises(ResourceAttemptsError) as raised:
        RuntimeArtifactAcquirer({}).acquire(request)
    assert [attempt["hub"] for attempt in raised.value.context["attempts"]] == ["one", "two"]

def test_provenance_identity_ignores_display_facts_and_rejects_changes():
    left = RunProvenance({"snapshot_id": "s", "metadata": {"label": "a"}})
    right = RunProvenance({"metadata": {"label": "b"}, "snapshot_id": "s"})
    left.assert_resume_compatible(right)
    with pytest.raises(ResumeIdentityMismatchError):
        left.assert_resume_compatible(RunProvenance({"snapshot_id": "x"}))

def test_prepared_dataset_scope_cleanup_is_idempotent_and_typed():
    class Pipeline:
        calls = 0
        def release(self, prepared, config):
            self.calls += 1
            raise RuntimeError("cleanup")
    pipeline = Pipeline()
    with pytest.raises(LifecycleCleanupError):
        PreparedDatasetScope(pipeline, object(), object()).release()
    assert pipeline.calls == 1
