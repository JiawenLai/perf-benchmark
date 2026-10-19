from urllib.parse import parse_qs, urlsplit

import orjson
import pytest

from perf_benchmark.app.results.projections import request_view


@pytest.mark.parametrize("attempt,clock_known", [(False, True), (True, True), (True, False)])
def test_request_trace_navigation_uses_native_explore_state_and_exact_request_range(attempt, clock_known):
    trace_id = "fedcba9876543210fedcba9876543210" if attempt else "0123456789abcdef0123456789abcdef"
    request = {
        "admitted_ns": 1_005_000_000,
        "started_ns": 1_007_000_000,
        "result_ready_ns": 1_033_000_000,
        "trace_context": {"trace_id": trace_id, "span_id": "0123456789abcdef", "sampled": True},
    }
    row = {
        "turn_id": "turn-1", "trial_id": "run-1:trial-1", "session_id": "session-1",
        "status": "succeeded", "ordinal": 0, "usage": {}, "metrics": {},
        "trial_ordinal": 0, "session_ordinal": 0, "turn_ordinal": 0,
        "measurements": request if attempt else {
            "request": request,
            "lifecycle": {"started_ns": 1_000_000_000, "completed_ns": 1_040_000_000},
        },
    }
    if attempt:
        row["attempt"] = 1
    clock = {"monotonic_ns": 1_000_000_000, "unix_ns": 1_700_000_000_000_000_000} if clock_known else None
    value = request_view(row, clock)
    url = urlsplit(value["trace_url"])
    parameters = parse_qs(url.query)
    assert "left" not in parameters
    assert parameters["schemaVersion"] == ["1"]
    panes = orjson.loads(parameters["panes"][0])
    assert list(panes) == ["workbench"]
    pane = panes["workbench"]
    query = {"refId": "A", "datasource": {"type": "tempo", "uid": "tempo"},
             "queryType": "traceql", "query": trace_id, "turn_id": "turn-1"}
    if attempt:
        query["attempt"] = 1
    expected = {"datasource": "tempo", "queries": [query]}
    if clock_known:
        begin, end = (1_700_000_000_005, 1_700_000_000_033) if attempt else (
            1_700_000_000_000, 1_700_000_000_040)
        expected["range"] = {"from": str(begin), "to": str(end)}
        assert (value["start_ms"], value["end_ms"]) == (begin, end)
    else:
        assert (value["start_ms"], value["end_ms"]) == (None, None)
    assert pane == expected
    assert url.path == "/explore"
    assert "session" not in url.query
    assert "var-session" not in url.query
    assert value["trace_id"] == trace_id
    assert value["session_id"] == "session-1"
    assert value["trial_id"] == "run-1:trial-1"
    assert value["turn_id"] == "turn-1"
