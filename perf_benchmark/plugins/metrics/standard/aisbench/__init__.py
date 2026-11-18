"""AISBench 5205238 native report over the final profiling requests."""

from collections import defaultdict

from perf_benchmark.core.models import MetricWindowMeasurement
from perf_benchmark.pipeline.contracts.results import MetricPoint
from perf_benchmark.pipeline.results.measurement import AttemptFact, TurnFact

from .calculator import Calculator, COMMON_UNITS, REQUEST_UNITS, STATISTICS, RequestObservation


WINDOWS = ("aisbench_total", "aisbench_stable")
FORMULA_VERSION = "aisbench-5205238-v1"
_INPUT_DEPENDENT = {"InputTokens", "Total Input Tokens",
                    "Input Token Throughput", "Total Token Throughput"}
_OUTPUT_DEPENDENT = {"OutputTokens", "OutputTokenThroughput", "Total Generated Tokens",
                     "Output Token Throughput", "Total Token Throughput"}


class Profile:
    def __init__(self, db):
        self.calculator = Calculator(db)
        self.usage_by_trial = defaultdict(dict)

    def consume(self, facts):
        observations = defaultdict(list)
        for fact in facts:
            if not isinstance(fact, TurnFact) or fact.phase != "profiling":
                continue
            previous = self.usage_by_trial[fact.trial_id]
            usage = fact.response_frame_usage
            if isinstance(fact, AttemptFact):
                # The pinned Chat client reuses its RequestOutput across attempts.
                # Even an empty mapping here replaces both previous counters.
                if fact.response_frame_ns is None:
                    # An unrepresentable attempt may have replaced prior counts.
                    previous[fact.id] = None
                elif usage is not None:
                    previous[fact.id] = usage
                continue
            # A new upstream RequestOutput starts with both counters at zero.
            last_usage = previous.pop(fact.id, {})
            if usage is None:
                usage = last_usage
            observations[fact.trial_id].append(_observation(fact, usage))
        for trial_id, rows in observations.items():
            self.calculator.add(trial_id, rows)

    def release(self, trial_id):
        self.usage_by_trial.pop(trial_id, None)
        self.calculator.release(trial_id)

    def trial_report(self, fact):
        points, windows, retokenizations = [], [], {}
        for window in WINDOWS:
            stage = window.removeprefix("aisbench_")
            report = self.calculator.summarize(fact.trial_id, stage, fact.load_profile.max_concurrency)
            start, end = report.start_ns, report.end_ns
            duration = (end / 1_000_000_000 - start / 1_000_000_000
                        if start is not None and end is not None else None)
            window_reason = report.error or ("time_points_unavailable" if duration is None else None)
            windows.append(MetricWindowMeasurement(
                window, start, end, duration, "unavailable" if window_reason else "available", window_reason,
            ))
            if not report.error:
                retokenizations[stage] = {"input_requests": report.input_retokenizations,
                                          "output_requests": report.output_retokenizations}
            for name, unit in (REQUEST_UNITS | COMMON_UNITS).items():
                request_metric = name in REQUEST_UNITS
                for stat in (*STATISTICS, "N") if request_metric else ("value",):
                    value = report.request.get(name, {}).get(stat) if request_metric else report.common.get(name)
                    reason = None if value is not None else (
                        report.stat_reasons.get((name, stat)) or report.reasons.get(name) or report.error)
                    points.append(MetricPoint(
                        "trial", fact.trial_id, window, name, stat, value, "count" if stat == "N" else unit,
                        FORMULA_VERSION, "available" if value is not None else "unavailable", reason,
                        _source(name, stat, report) if value is not None else None,
                    ))
        return points, windows, retokenizations


def _observation(fact, usage):
    captured = fact.response_frame_ns is not None
    counts = usage if captured and usage is not None else {}
    estimates = fact.response_frame_retokenized or {}
    prompt, output = counts.get("prompt_tokens"), counts.get("completion_tokens")
    # In 5205238 recursive_update turns zero into None before the summarizer
    # invokes its tokenizer. A positive service count is sufficient by itself.
    usage_known = captured and usage is not None
    input_fallback = usage_known and not prompt
    output_fallback = usage_known and not output
    if input_fallback:
        prompt = estimates.get("prompt_tokens")
    if output_fallback:
        output = estimates.get("completion_tokens")
    return RequestObservation(
        succeeded=fact.status == "succeeded" and (not captured or bool(fact.response_frame_ns)),
        start_ns=fact.request_ns, points_ns=fact.response_frame_ns,
        streaming=None if fact.response_mode is None else fact.response_mode == "stream",
        input_tokens=None if prompt == "invalid" else prompt, output_tokens=None if output == "invalid" else output,
        input_retokenization_required=input_fallback, output_retokenization_required=output_fallback,
        invalid_input_usage=prompt == "invalid", invalid_output_usage=output == "invalid",
    )


def _source(name, stat, report):
    if name == "Max Concurrency":
        return "trial_load_profile"
    if stat == "N":
        return "final_profiling_turns"
    if name == "PrefillTokenThroughput":
        return "aisbench_tokenizer" if report.prefill_uses_tokenizer else "final_profiling_turns"
    if name == "TPOT":
        return "aisbench_tokenizer" if report.tpot_uses_tokenizer else "final_profiling_turns"
    if ((name in _INPUT_DEPENDENT and report.input_retokenizations)
            or (name in _OUTPUT_DEPENDENT and report.output_retokenizations)):
        return "aisbench_tokenizer"
    return "final_profiling_turns"
