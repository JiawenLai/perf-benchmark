import base64
import gzip
from hashlib import sha256
import json
import sqlite3

import pytest

from benchmarks.trace_receiver import identity_summary, receiver_evidence, sqlite_sampled_requests, verify_capture


trace_service = pytest.importorskip("opentelemetry.proto.collector.trace.v1.trace_service_pb2")
trace_proto = pytest.importorskip("opentelemetry.proto.trace.v1.trace_pb2")
common = pytest.importorskip("opentelemetry.proto.common.v1.common_pb2")

TRACE, SPAN, PARENT = "01" * 16, "02" * 8, "03" * 8


def span(**changes):
    fields = {"benchmark.run_id": "run", "benchmark.trial_id": "trial", "benchmark.session_id": "session",
              "benchmark.turn_id": "turn", "benchmark.attempt": 1, "sampling.server_details_may_be_missing": False}
    fields.update(changes.pop("attributes", {}))
    attributes = [common.KeyValue(key=key, value=common.AnyValue(**{
        "bool_value" if type(value) is bool else "int_value" if type(value) is int else "string_value": value,
    })) for key, value in fields.items()]
    return trace_proto.Span(name="benchmark.attempt", trace_id=bytes.fromhex(TRACE), span_id=bytes.fromhex(SPAN),
                            parent_span_id=bytes.fromhex(PARENT), attributes=attributes, **changes)


def expected():
    return {"run_id": "run", "sampled_requests": identity_summary([
        ("benchmark.attempt", TRACE, SPAN, PARENT, "run", "trial", "session", "turn", 1),
    ]), "trace_decisions": {"attempts": 1, "missing": 0, "invalid": 0}}


def capture(spans=None, *, raw=None, encoding=""):
    if raw is None:
        request = trace_service.ExportTraceServiceRequest()
        request.resource_spans.add().scope_spans.add().spans.extend(spans if spans is not None else [span()])
        raw = request.SerializeToString()
    if encoding == "gzip":
        raw = gzip.compress(raw)
    return {"requests": 1, "bytes": len(raw), "captured_bytes": len(raw), "dropped_requests": 0, "read_errors": 0,
            "bodies": [{"body": base64.b64encode(raw).decode(), "content_type": "application/x-protobuf", "content_encoding": encoding}]}


def verify(value, **summary):
    return verify_capture(value, expected(), {"trace_exported_spans": 1, "trace_processed_request_spans": 1, **summary})


@pytest.mark.parametrize("encoding", ["", "gzip"])
def test_independent_wire_capture_matches_sqlite_identity_and_sdk_counts(encoding):
    result = verify(capture(encoding=encoding))
    assert result["status"] == "matched"
    assert result["received_spans"] == result["span_counts"]["benchmark.attempt"] == 1
    assert result["sampled_requests"] == expected()["sampled_requests"]
    assert "bodies" not in result


@pytest.mark.parametrize("changes", [
    {"dropped_requests": 1}, {"read_errors": 1}, {"requests": 2}, {"captured_bytes": 1}, {"bytes": 1},
])
def test_capture_limit_or_partial_capture_is_never_complete(changes):
    value = capture()
    value.update(changes)
    assert "incomplete_capture" in verify(value)["errors"]


def test_malformed_wire_bytes_cannot_be_export_evidence():
    result = verify(capture(raw=b"not protobuf"))
    assert result["status"] == "mismatch"
    assert result["decode_errors"] == 1
    assert "malformed_otlp" in result["errors"]


@pytest.mark.parametrize("field", ["trace_exported_spans", "trace_processed_request_spans"])
def test_sdk_count_mismatch_is_not_accepted(field):
    result = verify(capture(), **{field: 2})
    assert result["status"] == "mismatch"
    reason = "sdk_exported_count_mismatch" if field == "trace_exported_spans" else "sdk_request_count_mismatch"
    assert reason in result["errors"]


def test_duplicate_trace_and_span_ids_cannot_hide_in_total_counts():
    result = verify(capture([span(), span()]), trace_exported_spans=2, trace_processed_request_spans=2)
    assert result["duplicate_spans"] == 1
    assert "duplicate_span_identity" in result["errors"]


def test_output_diagnostic_span_requires_its_recorded_attempt_parent():
    output = span()
    output.name = "benchmark.output_events"
    output.parent_span_id = bytes.fromhex(SPAN)
    output.span_id = sha256((SPAN + ":output-events").encode()).digest()[:8]
    result = verify(capture([output, span()]), trace_exported_spans=2)
    assert result["status"] == "matched"
    result = verify(capture([output]), trace_processed_request_spans=0)
    assert "invalid_span_identity" in result["errors"]


@pytest.mark.parametrize("field,value", [("trace_id", bytes(16)), ("span_id", b"short"), ("parent_span_id", bytes(8))])
def test_invalid_or_zero_ids_are_rejected(field, value):
    item = span()
    setattr(item, field, value)
    assert "invalid_span_identity" in verify(capture([item]))["errors"]


@pytest.mark.parametrize("attributes", [
    {"benchmark.run_id": "other-run"}, {"benchmark.attempt": 2}, {"benchmark.turn_id": "other-turn"},
])
def test_same_span_count_with_wrong_run_or_attempt_identity_is_rejected(attributes):
    result = verify(capture([span(attributes=attributes)]))
    assert result["status"] == "mismatch"
    assert "sqlite_sampled_identity_mismatch" in result["errors"]


def test_external_endpoint_without_independent_capture_is_unavailable():
    assert receiver_evidence(None, expected(), {}) == {
        "status": "unavailable", "reason": "external_endpoint_has_no_independent_receiver_capture",
    }


def test_missing_capture_endpoint_releases_http_error_response():
    import gc
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread
    import warnings

    class MissingCapture(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_error(404)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), MissingCapture) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", ResourceWarning)
                result = receiver_evidence(f"http://127.0.0.1:{server.server_port}", expected(), {})
                gc.collect()
                assert result == {"status": "unavailable", "reason": "HTTPError"}
                assert not [warning for warning in caught if issubclass(warning.category, ResourceWarning)]
        finally:
            server.shutdown()
            thread.join()


def sqlite_facts(tmp_path):
    path = tmp_path / "facts.db"
    with sqlite3.connect(path) as connection:
        connection.executescript("""
            CREATE TABLE trials(trial_id TEXT,run_id TEXT);
            CREATE TABLE sessions(id INTEGER,session_id TEXT,trial_id TEXT);
            CREATE TABLE turn_keys(id INTEGER,turn_id TEXT,session_key INTEGER);
            CREATE TABLE request_facts(id INTEGER,trace_json TEXT);
            CREATE TABLE attempts(turn_key INTEGER,attempt INTEGER,fact_id INTEGER);
            INSERT INTO trials VALUES ('trial','run'),('other-trial','other-run');
            INSERT INTO sessions VALUES (1,'session','trial'),(2,'other-session','other-trial');
            INSERT INTO turn_keys VALUES (1,'turn',1),(2,'other-turn',1),(3,'other-run-turn',2);
            INSERT INTO attempts VALUES (1,1,1),(2,1,2),(3,1,1);
        """)
        for identity, sampled in [(1, True), (2, False)]:
            connection.execute("INSERT INTO request_facts VALUES (?,?)", (identity, json.dumps({
                "trace_id": TRACE, "span_id": SPAN, "parent_span_id": PARENT, "sampled": sampled,
            })))
    return path


def test_sqlite_expectation_uses_recorded_sampling_and_run_identity(tmp_path):
    actual = sqlite_sampled_requests(sqlite_facts(tmp_path), "run")
    assert actual == {**expected(), "trace_decisions": {"attempts": 2, "missing": 0, "invalid": 0}}
    assert verify_capture(capture(), actual, {
        "trace_exported_spans": 1, "trace_processed_request_spans": 1,
    })["status"] == "matched"


def test_missing_trace_decision_cannot_hide_an_attempt_from_receiver_coverage(tmp_path):
    path = sqlite_facts(tmp_path)
    with sqlite3.connect(path) as connection:
        connection.executescript("""
            INSERT INTO turn_keys VALUES (4,'missing-trace-turn',1);
            INSERT INTO request_facts VALUES (3,NULL);
            INSERT INTO attempts VALUES (4,1,3);
        """)
    result = verify_capture(capture(), sqlite_sampled_requests(path, "run"), {
        "trace_exported_spans": 1, "trace_processed_request_spans": 1,
    })
    assert result["status"] == "mismatch"
    assert "sqlite_trace_decision_coverage_invalid" in result["errors"]
    assert result["trace_decisions"] == {"attempts": 3, "missing": 1, "invalid": 0}


@pytest.mark.parametrize("trace", [
    {}, {"trace_id": TRACE, "span_id": SPAN, "parent_span_id": PARENT},
    {"trace_id": TRACE, "span_id": SPAN, "parent_span_id": PARENT, "sampled": 0},
    {"trace_id": TRACE, "span_id": SPAN, "parent_span_id": PARENT, "sampled": "false"},
    {"trace_id": "0" * 32, "span_id": SPAN, "parent_span_id": PARENT, "sampled": False},
    {"trace_id": TRACE, "span_id": "short", "parent_span_id": PARENT, "sampled": False},
    {"trace_id": TRACE, "span_id": SPAN, "sampled": False},
    None, "malformed-json",
])
def test_invalid_trace_decision_cannot_hide_behind_one_valid_sample(tmp_path, trace):
    path = sqlite_facts(tmp_path)
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE request_facts SET trace_json=? WHERE id=2", (
            trace if trace == "malformed-json" else json.dumps(trace),
        ))
    actual = sqlite_sampled_requests(path, "run")
    assert actual["trace_decisions"] == {"attempts": 2, "missing": 0, "invalid": 1}
    result = verify_capture(capture(), actual, {
        "trace_exported_spans": 1, "trace_processed_request_spans": 1,
    })
    assert result["status"] == "mismatch"
    assert "sqlite_trace_decision_coverage_invalid" in result["errors"]
