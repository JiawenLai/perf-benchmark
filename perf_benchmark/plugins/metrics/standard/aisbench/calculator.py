"""AISBench request and stage calculations at 5205238fbaaff7dfb1894c5f7745cc1eae00529b."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import nullcontext
from dataclasses import dataclass, field
from math import isfinite, isinf, nan, inf
from pathlib import Path
from tempfile import TemporaryFile
from typing import Literal

import duckdb
import numpy as np
import pyarrow as pa


STATISTICS = ("Average", "Min", "Max", "Median", "P75", "P90", "P99")
REQUEST_UNITS = {
    "E2EL": "ms", "TTFT": "ms", "TPOT": "ms", "ITL": "ms",
    "InputTokens": "tokens", "OutputTokens": "tokens",
    "OutputTokenThroughput": "tok/s", "PrefillTokenThroughput": "tok/s",
}
COMMON_UNITS = {
    "Benchmark Duration": "ms", "Total Requests": "requests", "Failed Requests": "requests",
    "Success Requests": "requests", "Concurrency": "requests", "Max Concurrency": "requests",
    "Request Throughput": "req/s", "Total Input Tokens": "tokens",
    "Total Generated Tokens": "tokens", "Input Token Throughput": "tok/s",
    "Output Token Throughput": "tok/s", "Total Token Throughput": "tok/s",
}


@dataclass(frozen=True, slots=True)
class RequestObservation:
    """Final profiling detail with verified token counts. Points exclude start and DONE."""

    succeeded: bool
    start_ns: int | None = None
    points_ns: Sequence[int] | None = None
    streaming: bool | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    input_retokenization_required: bool = False
    output_retokenization_required: bool = False
    invalid_input_usage: bool = False
    invalid_output_usage: bool = False


@dataclass(slots=True)
class Report:
    request: dict[str, dict[str, float | int]] = field(default_factory=dict)
    common: dict[str, float | int] = field(default_factory=dict)
    reasons: dict[str, str] = field(default_factory=dict)
    stat_reasons: dict[tuple[str, str], str] = field(default_factory=dict)
    start_ns: int | None = None
    end_ns: int | None = None
    error: str | None = None
    input_retokenizations: int = 0
    output_retokenizations: int = 0
    prefill_uses_tokenizer: bool = False
    tpot_uses_tokenizer: bool = False

    @classmethod
    def unavailable(cls, reason: str) -> Report:
        return cls(error=reason, reasons=dict.fromkeys((*REQUEST_UNITS, *COMMON_UNITS), reason))


_SCHEMA = pa.schema([
    ("trial_id", pa.string()), ("seq", pa.int64()), ("succeeded", pa.bool_()),
    ("start_ns", pa.int64()), ("end_ns", pa.int64()), ("start_s", pa.float64()),
    ("end_s", pa.float64()), ("streaming", pa.bool_()),
    ("input_tokens", pa.int64()), ("output_tokens", pa.int64()),
    ("input_retokenization_required", pa.bool_()), ("output_retokenization_required", pa.bool_()),
    ("invalid_input_usage", pa.bool_()), ("invalid_output_usage", pa.bool_()),
    ("latency", pa.float64()), ("ttft", pa.float64()), ("tpot", pa.float64()),
    ("output_rate", pa.float64()), ("prefill_rate", pa.float64()),
    ("gaps", pa.list_(pa.float64())), ("has_decode", pa.bool_()),
])

_COLUMNS = {
    "E2EL": "latency", "TTFT": "ttft", "TPOT": "tpot", "ITL": "unnest(gaps)",
    "InputTokens": "input_tokens", "OutputTokens": "output_tokens",
    "OutputTokenThroughput": "output_rate", "PrefillTokenThroughput": "prefill_rate",
}

_VECTOR_ROWS = 65_536
_NS_PER_SECOND = 1_000_000_000


def _tokens(value: int | None) -> int | None:
    if isinstance(value, (int, np.integer)) and not isinstance(value, bool) and value >= 0:
        return int(value)
    return None


def _request_row(trial_id: str, seq: int, request: RequestObservation) -> dict:
    row = {"trial_id": trial_id, "seq": seq, "succeeded": request.succeeded}
    if not request.succeeded:
        # The upstream summarizer retains only the status of a failed request.
        return row
    prompt, output = _tokens(request.input_tokens), _tokens(request.output_tokens)
    start, points = request.start_ns, request.points_ns
    row.update(input_tokens=prompt, output_tokens=output, streaming=request.streaming,
               input_retokenization_required=request.input_retokenization_required,
               output_retokenization_required=request.output_retokenization_required,
               invalid_input_usage=request.invalid_input_usage, invalid_output_usage=request.invalid_output_usage)
    if start is None or points is None or not len(points):
        return row
    if request.streaming is False and len(points) != 1:
        return row
    # Native time_points is an array of float64 seconds. Subtraction happens
    # after converting the absolute clock, including for nearly-coincident events.
    start_s = int(start) / _NS_PER_SECOND
    if points[-1] <= 2**53:
        seconds = np.asarray(points, dtype=np.float64) / _NS_PER_SECOND
    else:
        # Above float64's exact integer range, casting nanoseconds before
        # division can move a frame onto a different native clock tick.
        seconds = np.fromiter((int(t) / _NS_PER_SECOND for t in points),
                              dtype=np.float64, count=len(points))
    gaps = np.diff(seconds)
    first_delay = float(seconds[0]) - start_s
    if first_delay < 0 or np.any(gaps < 0):
        return row
    end_s = float(seconds[-1])
    latency = end_s - start_s
    row.update(start_ns=start, end_ns=points[-1], start_s=start_s, end_s=end_s, latency=latency, gaps=gaps,
               has_decode=bool(gaps.any()))
    if output is not None:
        # NumPy scalar division yields IEEE nonfinite results for this upstream
        # observation. Keep them in disposable calculations to reproduce every
        # affected statistic; the public report stores an explicit reason instead.
        row["output_rate"] = output / latency if latency else (inf if output else nan)
    if request.streaming is None:
        return row
    ttft = first_delay if request.streaming else 0.0
    row["ttft"] = ttft
    if not request.streaming or latency == ttft or (output is not None and output <= 1):
        row["tpot"] = 0.0
    elif output is not None:
        row["tpot"] = (latency - ttft) / (output - 1)
    if not ttft:
        row["prefill_rate"] = 0.0
    elif prompt is not None:
        row["prefill_rate"] = prompt / ttft
    return row


class Calculator:
    """Owns disposable, spillable derived data on the Metrics owner thread."""

    def __init__(self, db: duckdb.DuckDBPyConnection) -> None:
        self.db = db
        self.sequence = 0
        self.spill_dir = db.execute("SELECT current_setting('temp_directory')").fetchone()[0]
        # Create the temp table with exactly the Arrow ingestion schema.
        self.db.register("aisbench_schema", _SCHEMA.empty_table())
        try:
            self.db.execute("CREATE TEMP TABLE aisbench_requests AS FROM aisbench_schema")
        finally:
            self.db.unregister("aisbench_schema")

    def add(self, trial_id: str, rows: Sequence[RequestObservation]) -> None:
        if not rows:
            return
        data = [_request_row(trial_id, i, row) for i, row in enumerate(rows, self.sequence)]
        self.db.from_arrow(pa.Table.from_pylist(data, schema=_SCHEMA)).insert_into("aisbench_requests")
        self.sequence += len(data)

    def release(self, trial_id: str) -> None:
        self.db.execute("DELETE FROM aisbench_requests WHERE trial_id = ?", [trial_id])

    def _stable_bounds(self, trial_id: str, max_concurrency: int) -> tuple[int | None, int | None]:
        # Python's stable sort of the upstream [start0, end0, start1, end1, ...]
        # orders equal clocks by successful detail order, then start before end.
        return self.db.execute("""
            WITH requests AS (
                SELECT seq, start_ns, end_ns, start_s, end_s
                FROM aisbench_requests WHERE trial_id = ? AND succeeded
            ), events AS (
                SELECT seq, start_ns AS at_ns, start_s AS at_s, 1 AS step FROM requests
                UNION ALL
                SELECT seq, end_ns AS at_ns, end_s AS at_s, -1 AS step FROM requests
            ), levels AS (
                SELECT *, row_number() OVER w AS event_no, sum(step) OVER w AS concurrency
                FROM events
                WINDOW w AS (ORDER BY at_s, seq, step DESC
                             ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
            ), hits AS (
                SELECT *, count(*) FILTER (WHERE step = 1) OVER (ORDER BY event_no) AS starts
                FROM levels WHERE concurrency = ?
            )
            SELECT arg_min(at_ns, event_no) FILTER (WHERE starts = 2 AND step = 1),
                   arg_max(at_ns, event_no) FROM hits
        """, [trial_id, max_concurrency]).fetchone()

    def _stable_counts(self, trial_id: str, start: float, end: float) -> tuple[int, int]:
        # StablePerfMetricCalculator indexes the full status array with positions
        # in the compact successful-details array. These positions differ after failures.
        return self.db.execute("""
            WITH all_status AS (
                SELECT row_number() OVER (ORDER BY seq) AS pos, succeeded
                FROM aisbench_requests WHERE trial_id = ?
            ), details AS (
                SELECT row_number() OVER (ORDER BY seq) AS pos, start_s AS t
                FROM aisbench_requests WHERE trial_id = ? AND succeeded
            )
            SELECT count(*), count(*) FILTER (WHERE succeeded)
            FROM details JOIN all_status USING (pos) WHERE t BETWEEN ? AND ?
        """, [trial_id, trial_id, start, end]).fetchone()

    def summarize(self, trial_id: str, stage: Literal["total", "stable"],
                  max_concurrency: int | None) -> Report:
        if stage not in {"total", "stable"}:
            raise ValueError(f"unknown AISBench stage {stage!r}")
        n, successes, timed, start, end = self.db.execute("""
            SELECT count(*), count(*) FILTER (WHERE succeeded), count(latency),
                   min(start_ns), max(end_ns) FROM aisbench_requests WHERE trial_id = ?
        """, [trial_id]).fetchone()
        if not successes:
            return Report.unavailable("all_requests_failed")
        selection = "FROM aisbench_requests WHERE trial_id = ? AND succeeded"
        args: list = [trial_id]
        if stage == "stable":
            if max_concurrency is None:
                return Report.unavailable("max_concurrency_unavailable")
            if timed != successes:
                return Report.unavailable("time_points_unavailable")
            start, end = self._stable_bounds(trial_id, max_concurrency)
            if start is None or end is None:
                return Report.unavailable("stable_stage_not_found")
            bounds = (start / _NS_PER_SECOND, end / _NS_PER_SECOND)
            selection += " AND start_s BETWEEN ? AND ?"
            args.extend(bounds)
            n, successes = self._stable_counts(trial_id, *bounds)
        elif timed != successes:
            start = end = None

        # Only request scalars and derived inter-frame intervals survive ingestion.
        cursor = self.db.execute("""
            SELECT count(*) AS n, count(latency) AS timed, count(ttft) AS observed_mode,
                   count(input_tokens) AS inputs, count(output_tokens) AS outputs,
                   count(*) FILTER (WHERE input_retokenization_required) AS input_retokenizations,
                   count(*) FILTER (WHERE output_retokenization_required) AS output_retokenizations,
                   count(*) FILTER (WHERE input_retokenization_required AND input_tokens IS NOT NULL
                                    AND ttft > 0) > 0 AS prefill_uses_tokenizer,
                   count(*) FILTER (WHERE output_retokenization_required AND output_tokens IS NOT NULL
                                    AND streaming AND latency > ttft) > 0 AS tpot_uses_tokenizer,
                   count(*) FILTER (WHERE invalid_input_usage AND input_tokens IS NULL) AS invalid_inputs,
                   count(*) FILTER (WHERE invalid_output_usage AND output_tokens IS NULL) AS invalid_outputs,
                   count(*) FILTER (WHERE invalid_input_usage AND prefill_rate IS NULL) AS invalid_prefill,
                   count(*) FILTER (WHERE invalid_output_usage AND tpot IS NULL) AS invalid_tpots,
                   count(tpot) AS tpots, count(prefill_rate) AS prefill_rates,
                   max(ttft) AS max_ttft, max(tpot) AS max_tpot, sum(input_tokens) AS input_sum,
                   sum(output_tokens) AS output_sum, coalesce(sum(len(gaps)), 0) AS n_gaps,
                   count(*) FILTER (WHERE has_decode) AS n_decode,
                   arg_min(has_decode, seq) FILTER (WHERE len(gaps) > 0) AS first_decode
        """ + selection, args)
        counts = dict(zip((c[0] for c in cursor.description), cursor.fetchone()))
        report = Report(start_ns=start, end_ns=end, input_retokenizations=counts["input_retokenizations"],
                        output_retokenizations=counts["output_retokenizations"],
                        prefill_uses_tokenizer=counts["prefill_uses_tokenizer"],
                        tpot_uses_tokenizer=counts["tpot_uses_tokenizer"])
        reasons = _request_reasons(counts)
        latency_sum = None
        for name in REQUEST_UNITS:
            native_n = counts["n_decode"] if name in {"ITL", "TPOT"} else successes
            if reason := reasons[name]:
                report.reasons[name] = reason
                # The native N depends on successful details, or distinct
                # requests with nonzero intervals. Unobserved token values can
                # prevent computing statistics while the row and its N are known.
                if (name in {"E2EL", "InputTokens", "OutputTokens", "OutputTokenThroughput"}
                        or (name == "PrefillTokenThroughput" and not reasons["TTFT"])
                        or (name == "TPOT" and reason in {"output_tokens_unavailable", "invalid_output_usage"}
                            and counts["max_tpot"])):
                    report.request[name] = {"N": native_n}
                continue
            size = counts["n_gaps"] if name == "ITL" else counts["n"]
            stats, raw_sum = self._statistics(name, selection, args, size)
            finite_stats = {}
            for stat, value in stats.items():
                if isfinite(value):
                    finite_stats[stat] = value
                else:
                    report.stat_reasons[name, stat] = "aisbench_positive_infinity" if isinf(value) else "aisbench_nan"
            finite_stats["N"] = native_n
            report.request[name] = finite_stats
            if name == "E2EL":
                latency_sum = raw_sum
        _add_common(report, n, successes, counts, latency_sum, max_concurrency, stage)
        return report

    def _statistics(self, name: str, selection: str, args: list, count: int):
        """Use NumPy's reduction order and percentile interpolation on one numeric series."""
        dtype = np.int64 if name in {"InputTokens", "OutputTokens"} else np.float64
        # Exact percentiles need the whole series. A private on-disk vector bounds
        # heap use for long runs, including pooled per-frame intervals. It is
        # partitioned in place and discarded before calculating the next metric.
        if count > _VECTOR_ROWS:
            if self.spill_dir:
                Path(self.spill_dir).mkdir(parents=True, exist_ok=True)
            spill = TemporaryFile(dir=self.spill_dir or None)
        else:
            spill = nullcontext(None)
        with spill as file:
            data = (np.empty(count, dtype=dtype) if file is None else
                    np.memmap(file, dtype=dtype, mode="w+", shape=count))
            ordering = "seq, generate_subscripts(gaps, 1)" if name == "ITL" else "seq"
            reader = self.db.execute(
                f"SELECT {_COLUMNS[name]} {selection} ORDER BY {ordering}", args
            ).to_arrow_reader(_VECTOR_ROWS)
            offset = 0
            for batch in reader:
                values = batch.column(0).to_numpy()
                data[offset:offset + len(values)] = values
                offset += len(values)
            if offset != count:
                raise RuntimeError("AISBench selected series length changed during aggregation")
            # Upstream uses Python sum for observed concurrency and np.mean for
            # request-level averages. These reductions can round differently.
            raw_sum = float(sum(data)) if name == "E2EL" else None
            # Interpolating between positive infinity and a finite sample can
            # produce NaN. NumPy is also used by the pinned native calculator.
            with np.errstate(invalid="ignore"):
                values = (data.mean(), data.min(), data.max(),
                          *np.percentile(data, [50, 75, 90, 99], overwrite_input=True))
            stats = {stat: round(float(x), 4) for stat, x in zip(STATISTICS, values)}
            if REQUEST_UNITS[name] == "ms":
                stats = {stat: round(x * 1000, 4) for stat, x in stats.items()}
        return stats, raw_sum


def _token_reason(direction: str, missing: bool, invalid: int) -> str | None:
    if not missing:
        return None
    return f"invalid_{direction}_usage" if invalid else f"{direction}_tokens_unavailable"


def _request_reasons(c: dict) -> dict[str, str | None]:
    n = c["n"]
    time = "time_points_unavailable" if c["timed"] < n else None
    mode = time or ("response_mode_unavailable" if c["observed_mode"] < n else None)
    prompt = _token_reason("input", c["inputs"] < n, c["invalid_inputs"])
    output = _token_reason("output", c["outputs"] < n, c["invalid_outputs"])
    ttft = mode or (None if c["max_ttft"] else "aisbench_zero_ttft")
    tpot = mode or _token_reason("output", c["tpots"] < n, c["invalid_tpots"])
    return {
        "E2EL": time, "TTFT": ttft,
        "TPOT": tpot or (None if c["max_tpot"] else "aisbench_zero_tpot"),
        "ITL": mode or (None if c["first_decode"] else "aisbench_no_itl"),
        "InputTokens": prompt, "OutputTokens": output,
        "OutputTokenThroughput": time or output,
        "PrefillTokenThroughput": ttft or _token_reason("input", c["prefill_rates"] < n, c["invalid_prefill"]),
    }


def _add_common(report, n, successes, counts, latency_sum, max_concurrency, stage) -> None:
    common, reasons = report.common, report.reasons
    common.update({"Total Requests": n, "Failed Requests": n - successes, "Success Requests": successes})
    if max_concurrency is None:
        reasons["Max Concurrency"] = "max_concurrency_unavailable"
    else:
        common["Max Concurrency"] = max_concurrency
    if "InputTokens" in reasons:
        reasons["Total Input Tokens"] = reasons["InputTokens"]
    else:
        common["Total Input Tokens"] = counts["input_sum"]
    if "OutputTokens" in reasons:
        reasons["Total Generated Tokens"] = reasons["OutputTokens"]
    else:
        common["Total Generated Tokens"] = counts["output_sum"]

    duration = None
    if report.start_ns is None or report.end_ns is None:
        reasons["Benchmark Duration"] = "time_points_unavailable"
    else:
        # Upstream infer_time retains the NumPy scalar from time_points. Its
        # round differs from Python's float round at some decimal halfway values.
        duration = np.float64(report.end_ns / _NS_PER_SECOND - report.start_ns / _NS_PER_SECOND)
        common["Benchmark Duration"] = float(round(duration * 1000, 4))
    if duration:
        concurrency = float(round(latency_sum / duration, 4))
        common["Concurrency"] = min(concurrency, max_concurrency) if stage == "stable" else concurrency
        common["Request Throughput"] = float(round(successes / duration, 4))
    elif duration == 0:
        reasons["Request Throughput"] = "aisbench_positive_infinity" if successes else "aisbench_nan"
        if stage == "stable" and latency_sum:
            # Native min(+inf, configured maximum) for a zero-width stable interval.
            common["Concurrency"] = max_concurrency
        else:
            reasons["Concurrency"] = "aisbench_positive_infinity" if latency_sum else "aisbench_nan"
    else:
        reasons["Request Throughput"] = reasons["Concurrency"] = "time_points_unavailable"
    totals = (
        ("Input Token Throughput", ("Total Input Tokens",)),
        ("Output Token Throughput", ("Total Generated Tokens",)),
        ("Total Token Throughput", ("Total Input Tokens", "Total Generated Tokens")),
    )
    for name, parts in totals:
        if duration == 0:
            # Native skips the entire rate branch before consulting token totals.
            reasons[name] = "zero_duration"
            continue
        unavailable = [reasons[p] for p in parts if p in reasons]
        missing = next((r for r in unavailable if r in {"invalid_input_usage", "invalid_output_usage"}),
                       next(iter(unavailable), None))
        if missing or duration is None:
            reasons[name] = missing or "time_points_unavailable"
        else:
            common[name] = float(round(sum(common[p] for p in parts) / duration, 4))
