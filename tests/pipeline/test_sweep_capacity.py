"""Peak throughput and SLO compliance stay separate sweep summary fields."""

from perf_benchmark.core.models import freeze_snapshot
from perf_benchmark.pipeline.contracts.sweep import SweepRecord, TrialValidity
from perf_benchmark.plugins.exporter.sweep_capacity import describe_arrival, sweep_capacity


def _rps(value):
    return {
        "unit": "req/s",
        "formula_version": "test",
        "availability": "available",
        "unavailable_reason": None,
        "source": "test",
        "statistics": {"value": value},
        "statistic_metadata": {"value": {"availability": "available", "unit": "req/s"}},
    }


def _trial(trial_id, rate=None, *, mode="open-loop", distribution="constant", ramp=False):
    profile = {
        "mode": mode,
        "target_request_rate": rate,
        "arrival_distribution": distribution,
    }
    if ramp:
        profile["ramp_duration_s"] = 30.0
        profile["ramp_end_multiplier"] = 2.0
    return {"trial_id": trial_id, "load_profile": profile}


def _record(sequence, phase, status, value=None, trials=(), validity="pass", **kwargs):
    evidence = ()
    if validity is not None:
        evidence = tuple(
            TrialValidity(trial_id, "succeeded", validity) for trial_id in (trials or ("unused",))
        )
    return SweepRecord(
        "run", sequence, kwargs.pop("axis", "request_rate"), phase, status,
        value=value, trial_ids=tuple(trials), validity=evidence, **kwargs,
    )


class _Reader:
    def __init__(self, records, trials, metrics, *, missing=()):
        self._records = tuple(records)
        self._trials = tuple(trials)
        self._metrics = metrics
        self.missing = set(missing)
        self.windows = []

    def sweep_records(self, run_id):
        return self._records

    def trials(self, run_id):
        return self._trials

    def metric_points(self, run_id, *, scope, scope_id, window, names=None):
        self.windows.append(window)
        if scope_id in self.missing:
            return {"workload_rps": {**_rps(None), "availability": "unavailable",
                                     "unavailable_reason": "not_observed", "statistics": {}}}
        value = self._metrics.get(scope_id)
        return {} if value is None else {"workload_rps": _rps(value)}


def _open_loop_sweep():
    definition = _record(
        0, "definition", "running", validity=None,
        definition=freeze_snapshot({"slo": {"window": "overall", "rules": [
            {"metric": "ttft", "statistic": "p99", "op": "le", "value": "200ms"},
            {"metric": "itl", "statistic": "p99", "op": "le", "value": "25ms"},
        ]}}),
    )
    passing = (
        _record(1, "probe", "pass", 3.5, ("slow",), lower=3.5),
        _record(2, "probe", "pass", 3.5, ("fast",), lower=3.5),
    )
    peak = _record(3, "probe", "fail", 16, ("peak",), lower=3.5, upper=16)
    ignored = _record(4, "probe", "indeterminate", 32, ("spike",), validity="indeterminate",
                      lower=3.5, upper=16)
    final = _record(5, "finished", "boundary_confirmed", lower=3.5, upper=16,
                    reason="boundary_confirmed", validity=None)
    trials = (
        _trial("slow", 3.5),
        _trial("fast", 3.5),
        _trial("peak", 16),
        _trial("spike", 32),
    )
    metrics = {"slow": 3.4, "fast": 3.2, "peak": 13.0, "spike": 40.0}
    return (definition, *passing, peak, ignored, final), trials, metrics


def test_open_loop_keeps_peak_completed_rps_apart_from_compliance_arrival():
    records, trials, metrics = _open_loop_sweep()
    report = sweep_capacity(_Reader(records, trials, metrics), "run")
    assert report is not None
    assert report.peak.role == "peak_throughput"
    assert report.compliance.role == "slo_compliance"
    assert report.peak is not report.compliance
    assert report.peak.completed_rps == 13.0
    assert report.peak.arrival.label == "constant@16"
    assert report.peak.arrival.rps == 16.0
    assert report.peak.selection == "observed_max_completed_rps"
    assert report.compliance.axis_value == 3.5
    assert report.compliance.arrival.label == "constant@3.5"
    assert report.compliance.arrival.rps == 3.5
    assert report.compliance.completed_rps == 3.2
    assert report.compliance.selection == "confirmed_passing"
    assert report.peak.completed_rps != report.compliance.completed_rps
    assert report.compliance.completed_rps != report.compliance.arrival.rps
    assert report.search_status == "boundary_confirmed"


def test_indeterminate_and_missing_rps_do_not_become_the_peak():
    records, trials, metrics = _open_loop_sweep()
    report = sweep_capacity(_Reader(records, trials, metrics, missing={"peak"}), "run")
    assert report.peak.completed_rps == 3.2
    assert report.peak.axis_value == 3.5
    assert report.compliance.completed_rps == 3.2
    assert report.peak.role != report.compliance.role


def test_closed_loop_compliance_has_completed_rps_and_no_arrival_target():
    records = (
        _record(1, "probe", "pass", 8, ("c8",), axis="max_concurrency", lower=8),
        _record(2, "probe", "fail", 16, ("c16",), axis="max_concurrency", lower=8, upper=16),
        _record(3, "finished", "boundary_confirmed", axis="max_concurrency", lower=8, upper=16,
                validity=None),
    )
    trials = (
        _trial("c8", mode="closed-loop"),
        _trial("c16", mode="closed-loop"),
    )
    report = sweep_capacity(_Reader(records, trials, {"c8": 7.0, "c16": 12.0}), "run")
    assert report.compliance.axis_value == 8
    assert report.compliance.completed_rps == 7.0
    assert report.compliance.arrival.rps is None
    assert report.compliance.arrival.reason == "no_arrival_target"
    assert report.peak.completed_rps == 12.0
    assert report.peak.axis_value == 16
    assert report.peak.arrival.reason == "no_arrival_target"


def test_unconfirmed_pass_is_not_labeled_as_a_confirmed_boundary():
    records = (
        _record(1, "probe", "pass", 4, ("ok",), lower=4),
        _record(2, "finished", "budget_exhausted", lower=4, reason="max_trials", validity=None),
    )
    report = sweep_capacity(_Reader(records, (_trial("ok", 4),), {"ok": 3.9}), "run")
    assert report.compliance.selection == "observed_passing_unconfirmed"
    assert report.compliance.completed_rps == 3.9
    assert report.peak.selection == "observed_max_completed_rps"


def test_fixed_sweep_uses_highest_measured_pass_without_inventing_a_rate():
    records = (
        _record(1, "probe", "pass", 2, ("a",), lower=2),
        _record(2, "probe", "fail", 4, ("b",), lower=2, upper=4),
        _record(3, "finished", "completed", lower=2, upper=4, validity=None),
    )
    report = sweep_capacity(
        _Reader(records, (_trial("a", 2), _trial("b", 4)), {"a": 1.8, "b": 3.1}), "run",
    )
    assert report.compliance.selection == "highest_measured_passing"
    assert report.compliance.arrival.label == "constant@2"
    assert report.peak.arrival.label == "constant@4"
    assert report.peak.completed_rps == 3.1


def test_ramped_arrival_is_not_reported_as_constant_at_rate():
    records = (
        _record(1, "probe", "pass", 5, ("r",), lower=5),
        _record(2, "finished", "upper_limit_passed", lower=5, validity=None),
    )
    report = sweep_capacity(_Reader(records, (_trial("r", 5, ramp=True),), {"r": 4.0}), "run")
    assert report.compliance.arrival.reason == "ramped_arrival"
    assert report.compliance.arrival.label == "n/a"
    assert report.peak.completed_rps == 4.0
    assert report.compliance.completed_rps == 4.0
    assert report.peak.role != report.compliance.role


def test_custom_slo_window_is_the_only_completed_rps_source():
    records = (
        _record(0, "definition", "running", validity=None,
                definition=freeze_snapshot({"slo": {"window": "steady_occupancy"}})),
        _record(1, "probe", "pass", 1, ("t",), lower=1),
        _record(2, "finished", "upper_limit_passed", lower=1, validity=None),
    )
    reader = _Reader(records, (_trial("t", 1),), {"t": 1.0})
    report = sweep_capacity(reader, "run")
    assert reader.windows == ["steady_occupancy"]
    assert report.compliance.completed_rps == 1.0


def test_no_sweep_has_no_capacity_summary():
    assert sweep_capacity(_Reader((), (), {}), "run") is None


def test_no_passing_point_still_reports_peak():
    records = (
        _record(1, "probe", "fail", 1, ("only",), upper=1),
        _record(2, "finished", "no_feasible_point", upper=1, validity=None),
    )
    report = sweep_capacity(_Reader(records, (_trial("only", 1),), {"only": 0.4}), "run")
    assert report.compliance.selection == "unavailable"
    assert report.compliance.completed_reason == "no_passing_point"
    assert report.compliance.completed_rps is None
    assert report.peak.completed_rps == 0.4


def test_describe_arrival_does_not_treat_a_completion_count_as_constant_at():
    arrival = describe_arrival(
        {"mode": "closed-loop", "target_request_rate": None, "arrival_distribution": "constant"},
        axis_name="max_concurrency",
        axis_value=16,
    )
    assert arrival.rps is None
    assert "constant@" not in arrival.label
