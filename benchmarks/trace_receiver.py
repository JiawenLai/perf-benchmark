"""Post-run independent OTLP wire evidence; never used by request execution."""

import base64
from contextlib import closing
import gzip
from hashlib import sha256
import io
import json
import sqlite3


def identity_summary(identities):
    values = sorted(identities)
    encoded = json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()
    return {"count": len(values), "sha256": sha256(encoded).hexdigest()}


def sqlite_sampled_requests(path, run_id):
    """Read recorded sampling decisions after the final SQLite commit."""
    identities = []
    decisions = {"attempts": 0, "missing": 0, "invalid": 0}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
        rows = connection.execute("""
            SELECT t.trial_id,s.session_id,k.turn_id,a.attempt,f.trace_json
            FROM attempts a LEFT JOIN request_facts f ON f.id=a.fact_id
            JOIN turn_keys k ON k.id=a.turn_key JOIN sessions s ON s.id=k.session_key
            JOIN trials t ON t.trial_id=s.trial_id WHERE t.run_id=?
        """, (run_id,))
        for trial_id, session_id, turn_id, attempt, trace_json in rows:
            decisions["attempts"] += 1
            if trace_json is None:
                decisions["missing"] += 1
                continue
            try:
                trace = json.loads(trace_json)
            except (ValueError, TypeError):
                decisions["invalid"] += 1
                continue
            if (not isinstance(trace, dict) or type(trace.get("sampled")) is not bool
                    or any(not isinstance(trace.get(name), str) or len(trace[name]) != length
                           or any(char not in "0123456789abcdef" for char in trace[name])
                           or not int(trace[name], 16)
                           for name, length in (("trace_id", 32), ("span_id", 16), ("parent_span_id", 16)))):
                decisions["invalid"] += 1
                continue
            if trace["sampled"]:
                identities.append(("benchmark.attempt", trace["trace_id"], trace["span_id"],
                                   trace["parent_span_id"], run_id, trial_id, session_id, turn_id, attempt))
    return {"run_id": run_id, "sampled_requests": identity_summary(identities), "trace_decisions": decisions}


def verify_capture(capture, expected, observer):
    # Optional SDK/schema imports stay outside every non-observation path.
    from google.protobuf.message import DecodeError
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

    errors, sampled, seen, counts = [], [], set(), {}
    attempts, output_links = set(), []
    invalid = duplicates = decode_errors = received = 0
    bodies = capture["bodies"]
    raw_bytes = 0
    for record in bodies:
        try:
            raw = base64.b64decode(record["body"], validate=True)
            raw_bytes += len(raw)
            if record["content_type"] != "application/x-protobuf":
                raise ValueError("unsupported OTLP content type")
            encoding = record["content_encoding"]
            if encoding == "gzip":
                with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
                    raw = stream.read((16 << 20) + 1)
            elif encoding:
                raise ValueError("unsupported OTLP content encoding")
            if len(raw) > 16 << 20:
                raise ValueError("OTLP decoded body exceeds byte limit")
            request = ExportTraceServiceRequest.FromString(raw)
        except (DecodeError, ValueError, OSError, EOFError):
            decode_errors += 1
            continue
        for resource in request.resource_spans:
            for scope in resource.scope_spans:
                for span in scope.spans:
                    received += 1
                    counts[span.name] = counts.get(span.name, 0) + 1
                    key = (span.trace_id, span.span_id)
                    if key in seen:
                        duplicates += 1
                    seen.add(key)
                    attributes = {item.key: getattr(item.value, item.value.WhichOneof("value") or "string_value")
                                  for item in span.attributes}
                    names = ["benchmark.run_id", "benchmark.trial_id", "benchmark.session_id"]
                    if span.name == "benchmark.output_events":
                        names = ["benchmark.run_id", "benchmark.turn_id"]
                    elif span.name in {"benchmark.turn", "benchmark.attempt"}:
                        names.append("benchmark.turn_id")
                    valid = (len(span.trace_id) == 16 and any(span.trace_id)
                             and len(span.span_id) == 8 and any(span.span_id)
                             and span.name in {"benchmark.session", "benchmark.turn", "benchmark.attempt", "benchmark.output_events"}
                             and len(attributes) == len(span.attributes)
                             and all(isinstance(attributes.get(name), str) and attributes[name] for name in names)
                             and attributes.get("benchmark.run_id") == expected["run_id"])
                    if span.name in {"benchmark.attempt", "benchmark.output_events"}:
                        valid &= (len(span.parent_span_id) == 8 and any(span.parent_span_id)
                                  and type(attributes.get("benchmark.attempt")) is int
                                  and attributes["benchmark.attempt"] > 0)
                        if span.name == "benchmark.attempt":
                            valid &= type(attributes.get("sampling.server_details_may_be_missing")) is bool
                        else:
                            identity = int.from_bytes(sha256((span.parent_span_id.hex() + ":output-events").encode()).digest()[:8]) or 1
                            valid &= span.span_id == identity.to_bytes(8)
                    else:
                        valid &= not span.parent_span_id
                    if not valid:
                        invalid += 1
                        continue
                    if span.name in {"benchmark.attempt", "benchmark.output_events"}:
                        link = (span.trace_id, span.span_id if span.name == "benchmark.attempt" else span.parent_span_id,
                                attributes["benchmark.run_id"], attributes["benchmark.turn_id"], attributes["benchmark.attempt"])
                        if span.name == "benchmark.attempt":
                            attempts.add(link)
                        else:
                            output_links.append(link)
                    if span.name == "benchmark.attempt" and not attributes["sampling.server_details_may_be_missing"]:
                        sampled.append((span.name, span.trace_id.hex(), span.span_id.hex(), span.parent_span_id.hex(),
                                        *(attributes[name] for name in names), attributes["benchmark.attempt"]))
    invalid += sum(link not in attempts for link in output_links)
    if (capture.get("dropped_requests") or capture.get("read_errors")
            or capture["requests"] != len(bodies) or capture["bytes"] != raw_bytes
            or capture["captured_bytes"] != raw_bytes):
        errors.append("incomplete_capture")
    if decode_errors:
        errors.append("malformed_otlp")
    if invalid:
        errors.append("invalid_span_identity")
    if duplicates:
        errors.append("duplicate_span_identity")
    if received != observer.get("trace_exported_spans"):
        errors.append("sdk_exported_count_mismatch")
    if counts.get("benchmark.attempt", 0) != observer.get("trace_processed_request_spans"):
        errors.append("sdk_request_count_mismatch")
    decisions = expected.get("trace_decisions")
    if (not isinstance(decisions, dict)
            or any(type(decisions.get(name)) is not int or decisions[name] < 0 for name in ("attempts", "missing", "invalid"))
            or decisions["missing"] or decisions["invalid"]
            or decisions["attempts"] < expected["sampled_requests"]["count"]):
        errors.append("sqlite_trace_decision_coverage_invalid")
    actual_sampled = identity_summary(sampled)
    if actual_sampled != expected["sampled_requests"]:
        errors.append("sqlite_sampled_identity_mismatch")
    return {"status": "mismatch" if errors else "matched", "errors": errors,
            "received_requests": capture["requests"], "received_bytes": raw_bytes,
            "received_spans": received, "span_counts": counts,
            "sampled_requests": actual_sampled, "expected_sampled_requests": expected["sampled_requests"],
            "trace_decisions": decisions,
            "invalid_spans": invalid, "duplicate_spans": duplicates, "decode_errors": decode_errors,
            "capture_dropped_requests": capture.get("dropped_requests"),
            "capture_read_errors": capture.get("read_errors")}


def receiver_evidence(url, expected, observer):
    from urllib.error import HTTPError
    from urllib.request import urlopen

    if not url:
        return {"status": "unavailable", "reason": "external_endpoint_has_no_independent_receiver_capture"}
    if expected is None or observer is None:
        return {"status": "unavailable", "reason": "sqlite_or_observer_summary_missing"}
    try:
        with urlopen(url + "/control/otlp", timeout=10) as response:
            capture = json.load(response)
        return verify_capture(capture, expected, observer)
    except HTTPError as exc:
        exc.close()
        return {"status": "unavailable", "reason": type(exc).__name__}
    except Exception as exc:
        return {"status": "unavailable", "reason": type(exc).__name__}
