"""Display-only load positions use reliable starts and freeze at recorded stops."""

from copy import deepcopy

import pytest

from perf_benchmark.app.results import projections


SECOND = 1_000_000_000
START = 2 * SECOND
CLOCK = {"unix_ns": 1_700_000_000 * SECOND, "monotonic_ns": SECOND}
START_MS = 1_700_000_001_000
POSITION_FIELDS = (
    "elapsed_s", "position_ms", "planned_concurrency", "planned_request_rate",
    "planned_session_rate",
)


class Reader:
    def __init__(self, started=START):
        self.started = started

    def measurements(self, run_id, *, scope, scope_id):
        assert (run_id, scope, scope_id) == ("run", "trial", "trial")
        return {"load_started": {"started_ns": self.started}} if self.started is not None else {}


def trial(*, status="running", ramp=10, hold=20, concurrency=10, stop=None):
    return {
        "trial_id": "trial", "status": status, "parameters": {},
        "load_profile": {
            "load": {"ramp_up_s": ramp, "hold_s": hold},
            "target_concurrency": concurrency,
            "target_request_rate": 100, "target_session_rate": 20,
        },
        "scheduling": {"offering_stopped_ns": stop},
    }


def current_time(monkeypatch, elapsed):
    monkeypatch.setattr(projections, "time", lambda: 1_700_000_001 + elapsed)


@pytest.mark.parametrize("elapsed,stage,target,rate,position", [
    (0, "ramp", 1, 0, 0),
    (5, "ramp", 5, 50, 5),
    (10, "hold", 10, 100, 10),
    (20, "hold", 10, 100, 20),
    (30, "drain", 10, 100, 30),
    (35, "drain", 10, 100, 30),
])
def test_live_position_and_targets_follow_the_plan(monkeypatch, elapsed, stage, target, rate, position):
    current_time(monkeypatch, elapsed)
    row = trial()
    before = deepcopy(row)
    result = projections.load_schedule(Reader(), "run", row, CLOCK)
    assert result["phase_basis"] == "planned_timing"
    assert result["stage"] == stage
    assert result["elapsed_s"] == elapsed
    assert result["position_ms"] == START_MS + position * 1000
    assert result["planned_concurrency"] == target
    assert result["planned_request_rate"] == rate
    assert result["planned_session_rate"] == rate / 5
    assert row == before


@pytest.mark.parametrize("status", ["cancelled", "failed", "succeeded"])
def test_terminal_position_freezes_at_recorded_stop(monkeypatch, status):
    current_time(monkeypatch, 3600)
    result = projections.load_schedule(Reader(), "run", trial(status=status, stop=START + 4 * SECOND), CLOCK)
    assert result["stage"] == "finished"
    assert result["elapsed_s"] == 4
    assert result["position_ms"] == START_MS + 4000
    assert result["planned_concurrency"] == 4
    assert result["planned_request_rate"] == 40
    assert result["planned_session_rate"] == 8


def test_terminal_drain_elapsed_is_real_but_position_stays_at_plan_end(monkeypatch):
    current_time(monkeypatch, 3600)
    result = projections.load_schedule(Reader(), "run", trial(status="succeeded", stop=START + 35 * SECOND), CLOCK)
    assert result["elapsed_s"] == 35
    assert result["position_ms"] == START_MS + 30000
    assert result["planned_concurrency"] == 10


@pytest.mark.parametrize("started,status,clock,stop,stage", [
    (None, "running", CLOCK, None, "not_started"),
    (None, "cancelled", CLOCK, START + SECOND, "not_started"),
    (START, "running", None, None, "clock_not_observed"),
    (START, "cancelled", CLOCK, None, "finished"),
])
def test_missing_evidence_does_not_invent_a_position(monkeypatch, started, status, clock, stop, stage):
    current_time(monkeypatch, 3600)
    row = trial(status=status, stop=stop)
    row["started_at"] = "2020-01-01T00:00:00Z"
    row["finished_at"] = "2020-01-02T00:00:00Z"
    result = projections.load_schedule(Reader(started), "run", row, clock)
    assert result["stage"] == stage
    assert all(result[field] is None for field in POSITION_FIELDS)


def test_terminal_monotonic_stop_needs_no_wall_clock_for_elapsed_or_targets(monkeypatch):
    current_time(monkeypatch, 3600)
    result = projections.load_schedule(Reader(), "run", trial(status="cancelled", stop=START + 5 * SECOND), None)
    assert result["elapsed_s"] == 5
    assert result["planned_concurrency"] == 5
    assert result["planned_request_rate"] == 50
    assert result["position_ms"] is None


def test_zero_ramp_starts_at_full_target(monkeypatch):
    current_time(monkeypatch, 0)
    result = projections.load_schedule(Reader(), "run", trial(ramp=0), CLOCK)
    assert result["stage"] == "hold"
    assert result["planned_concurrency"] == 10
    assert result["planned_request_rate"] == 100
    assert result["planned_session_rate"] == 20


@pytest.mark.parametrize("elapsed", [0, 5, 10, 35])
def test_single_concurrency_has_no_artificial_growth(monkeypatch, elapsed):
    current_time(monkeypatch, elapsed)
    result = projections.load_schedule(Reader(), "run", trial(concurrency=1), CLOCK)
    assert result["planned_concurrency"] == 1


def test_open_loop_does_not_present_the_safety_cap_as_a_concurrency_target(monkeypatch):
    current_time(monkeypatch, 5)
    row = trial(concurrency=None)
    row["load_profile"]["max_concurrency"] = 64
    result = projections.load_schedule(Reader(), "run", row, CLOCK)
    assert result["planned_concurrency"] is None
    assert result["planned_request_rate"] == 50


def test_running_trial_uses_its_frozen_plan_before_final_facts(monkeypatch):
    current_time(monkeypatch, 5)
    row = trial()
    row["parameters"]["load_profile"] = row.pop("load_profile")
    row["load_profile"] = None
    result = projections.load_schedule(Reader(), "run", row, CLOCK)
    assert result["planned_concurrency"] == 5
