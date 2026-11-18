"""Read and compare whole AISBench performance tables at their published precision."""

from __future__ import annotations

import csv
import json
import math
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from pathlib import Path


# Native JSON/CSV display units and their corresponding ResultReader units.
COMMON_UNITS = {
    "Benchmark Duration": "ms", "Total Requests": "requests", "Failed Requests": "requests",
    "Success Requests": "requests", "Concurrency": "requests", "Max Concurrency": "requests",
    "Request Throughput": "req/s", "Total Input Tokens": "tokens", "Total Generated Tokens": "tokens",
    "Input Token Throughput": "tok/s", "Output Token Throughput": "tok/s", "Total Token Throughput": "tok/s",
}
REQUEST_UNITS = {
    "E2EL": "ms", "TTFT": "ms", "TPOT": "ms", "ITL": "ms",
    "InputTokens": "tokens", "OutputTokens": "tokens",
    "OutputTokenThroughput": "tok/s", "PrefillTokenThroughput": "tok/s",
}
STATISTICS = {"Average", "Min", "Max", "Median", "P75", "P90", "P99", "N"}
UNCONDITIONAL_ROWS = {"E2EL", "InputTokens", "OutputTokens", "OutputTokenThroughput"}
OMITTED_REQUEST_ROWS = {
    "TTFT": "aisbench_zero_ttft", "PrefillTokenThroughput": "aisbench_zero_ttft",
    "TPOT": "aisbench_zero_tpot", "ITL": "aisbench_no_itl",
}
NATIVE_IEEE = {"aisbench_positive_infinity": "inf", "aisbench_nan": "nan"}
ZERO_WIDTH_ABSENT_RATES = {"Input Token Throughput", "Output Token Throughput", "Total Token Throughput"}
DISPLAY_SUFFIX = {"ms": " ms", "tok/s": " token/s", "req/s": " req/s"}


def _unique_json_object(pairs):
    obj = {}
    for name, value in pairs:
        if name in obj:
            raise ValueError(f"Duplicate AISBench JSON key {name!r}")
        obj[name] = value
    return obj


def read_native_tables(source: Path) -> dict:
    """Read a sibling native common JSON and request CSV, preserving every published cell."""
    def new_stage():
        return {"common": {}, "request": {}}

    tables = {}
    # Native json.dump can emit a bare NaN or Infinity. Keep its exact token
    # as a JSON-safe string, distinct from a missing row or null.
    common = json.loads(source.read_text(encoding="utf-8"), object_pairs_hook=_unique_json_object, parse_constant=str)
    if missing := COMMON_UNITS.keys() - common.keys():
        raise ValueError(f"{source}: missing native common metrics {sorted(missing)}")
    for metric, values in common.items():
        for stage, value in values.items():
            tables.setdefault(stage, new_stage())["common"][metric] = value
    with source.with_suffix(".csv").open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream)
        fields = next(reader, [])
        if missing := STATISTICS.difference(fields):
            raise ValueError(f"{source.with_suffix('.csv')}: missing native columns {sorted(missing)}")
        if fields[:2] != ["Performance Parameters", "Stage"] or "N" not in fields or len(set(fields)) != len(fields):
            raise ValueError(f"Invalid AISBench CSV header in {source.with_suffix('.csv')}: {fields}")
        for row in reader:
            if len(row) != len(fields) or not all(row):
                raise ValueError(f"Incomplete AISBench CSV row: {row}")
            name, stage, *values = row
            if stage not in tables:
                raise ValueError(f"AISBench CSV stage {stage!r} missing from the common report")
            requests = tables[stage]["request"]
            if name in requests:
                raise ValueError(f"Duplicate AISBench row {stage}/{name}")
            # CSV stores dimensionless native numbers as text. Unit-bearing
            # strings retain the number and suffix exactly as published.
            requests[name] = {
                key: value if " " in value else json.loads(value)
                for key, value in zip(fields[2:], values, strict=True)
            }
    if not tables:
        raise ValueError(f"Missing AISBench stages in {source}")
    for stage, table in tables.items():
        cells = table["common"]
        mandatory = COMMON_UNITS.keys() - ZERO_WIDTH_ABSENT_RATES
        if missing := mandatory - cells.keys():
            raise ValueError(f"{source}, stage {stage}: missing native common values {sorted(missing)}")
        # A short, positive interval can round to 0.0 ms on display. The
        # native zero denominator also has a nonfinite request throughput.
        zero = (_decimal_and_unit(cells["Benchmark Duration"]) == (Decimal(0), "ms") and
                cells["Request Throughput"] in ("inf req/s", "nan req/s"))
        rates = ZERO_WIDTH_ABSENT_RATES & cells.keys()
        if zero and rates:
            raise ValueError(f"{source}, stage {stage}: unexpected zero-duration rates {sorted(rates)}")
        if not zero and (missing := ZERO_WIDTH_ABSENT_RATES - rates):
            raise ValueError(f"{source}, stage {stage}: missing native common rates {sorted(missing)}")
        if missing := UNCONDITIONAL_ROWS - table["request"].keys():
            raise ValueError(f"{source}, stage {stage}: missing native request rows {sorted(missing)}")
    return tables


def read_aisbench_profile(reader, run_id: str, trial_id: str, *, tokenizer_gaps=None) -> dict:
    """Read every native field. Explicitly audit unavailable tokenizer cells when requested."""
    scope = {"scope": "trial", "scope_id": trial_id}
    windows = {w["window"]: w for w in reader.metric_windows(run_id, **scope)}
    extra = {w for w in windows if w.startswith("aisbench_")} - {"aisbench_total", "aisbench_stable"}
    if extra:
        raise ValueError(f"Unexpected AISBench windows {sorted(extra)}")
    tables = {}
    for stage in ("total", "stable"):
        window = f"aisbench_{stage}"
        if window not in windows:
            raise ValueError(f"Missing ResultReader window {window}")
        available = windows[window]["availability"] == "available"
        reason = windows[window]["unavailable_reason"]
        if not available and reason not in {"stable_stage_not_found", "all_requests_failed"}:
            raise ValueError(f"{window}: cannot compare unavailable stage ({reason})")
        common, request = {}, {}
        points = reader.metric_points(run_id, **scope, window=window)
        for metric, record in points.items():
            is_common = metric in COMMON_UNITS
            if not is_common and metric not in REQUEST_UNITS:
                raise ValueError(f"Unexpected AISBench metric {window}/{metric}")
            if record.get("formula_version") != "aisbench-5205238-v1":
                raise ValueError(f"{window}/{metric}: unexpected formula version {record.get('formula_version')!r}")
            stats = record["statistics"]
            metadata = record["statistic_metadata"]
            if stats.keys() != metadata.keys() or not stats:
                raise ValueError(f"Statistics and metadata disagree for {window}/{metric}")
            for statistic, value in stats.items():
                path = f"{window}/{metric}/{statistic}"
                if is_common != (statistic == "value"):
                    raise ValueError(f"Unexpected statistic {path}")
                unit = "count" if statistic == "N" else (COMMON_UNITS if is_common else REQUEST_UNITS)[metric]
                meta = metadata[statistic]
                if meta["unit"] != unit:
                    raise ValueError(f"{path} has unit {meta['unit']!r}, expected {unit!r}")
                if meta["availability"] == "unavailable":
                    omission = meta["unavailable_reason"]
                    if not omission or value is not None:
                        raise ValueError(f"Invalid unavailable point {path}")
                    if not available and omission == reason:
                        continue
                    if OMITTED_REQUEST_ROWS.get(metric) == omission:
                        continue
                    zero_window = windows[window].get("duration_s") == 0
                    if zero_window and omission == "zero_duration" and metric in ZERO_WIDTH_ABSENT_RATES:
                        continue
                    if omission in NATIVE_IEEE:
                        token = NATIVE_IEEE[omission]
                        if zero_window and metric == "Concurrency":
                            common[metric] = {"inf": "Infinity", "nan": "NaN"}[token]
                            continue
                        if zero_window and metric == "Request Throughput":
                            common[metric] = f"{token} req/s"
                            continue
                        if metric == "OutputTokenThroughput" and statistic != "N":
                            request.setdefault(metric, {})[statistic] = f"{token} token/s"
                            continue
                    if tokenizer_gaps is not None and omission in {"input_tokens_unavailable", "output_tokens_unavailable"}:
                        tokenizer_gaps[(stage, metric, statistic)] = omission
                        continue
                    raise ValueError(f"{path}: cannot compare unobserved field ({omission})")
                if not available or meta["availability"] != "available" or meta["unavailable_reason"] is not None:
                    raise ValueError(f"Invalid available point {path}")
                if value is None or not math.isfinite(value):
                    raise ValueError(f"Expected a finite numeric value for {path}, got {value!r}")
                suffix = DISPLAY_SUFFIX.get(unit)
                display = f"{value}{suffix}" if suffix else value
                if is_common:
                    common[metric] = display
                else:
                    request.setdefault(metric, {})[statistic] = display
            expected_stats = {"value"} if is_common else STATISTICS
            if stats.keys() != expected_stats:
                raise ValueError(f"{window}/{metric} statistics: missing {sorted(expected_stats - stats.keys())}, "
                                 f"extra {sorted(stats.keys() - expected_stats)}")
        if missing := (COMMON_UNITS.keys() | REQUEST_UNITS.keys()) - points.keys():
            raise ValueError(f"{window}: missing metric records {sorted(missing)}")
        tables[stage] = {"common": common, "request": request} if available else None
    return tables


def _decimal_and_unit(value):
    # Equality uses every displayed decimal; spelling differences such as 1/1.0
    # are immaterial. Units, missing values and missing rows are structural.
    if isinstance(value, (int, float, str)) and not isinstance(value, bool):
        number, _, unit = str(value).partition(" ")
        if number in {"nan", "inf", "-inf", "NaN", "Infinity", "-Infinity"}:
            return number, unit
        try:
            parsed = Decimal(number)
            if parsed.is_finite():
                return parsed, unit
        except InvalidOperation:
            pass
    raise ValueError(f"Invalid AISBench cell {value!r}")


def compare_tables(expected, actual, path="AISBench") -> None:
    """Raise with the first mismatched stage, metric, statistic, unit or value."""
    if isinstance(expected, Mapping) and isinstance(actual, Mapping):
        if expected.keys() != actual.keys():
            raise ValueError(f"{path}: missing {sorted(expected.keys() - actual.keys())}, "
                             f"extra {sorted(actual.keys() - expected.keys())}")
        for key, value in expected.items():
            compare_tables(value, actual[key], f"{path}/{key}")
    elif expected is None or actual is None or isinstance(expected, Mapping) or isinstance(actual, Mapping):
        if expected is not actual:
            raise ValueError(f"{path}: expected {expected!r}, got {actual!r}")
    elif _decimal_and_unit(expected) != _decimal_and_unit(actual):
        raise ValueError(f"{path}: expected {expected!r}, got {actual!r}")
