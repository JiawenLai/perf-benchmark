from __future__ import annotations

import json
import math
from collections.abc import Mapping

from perf_benchmark.core.models import MetricName


def write_legacy_projection(cursor, payload: Mapping[str, object]) -> None:
    run = payload["run"]
    manifest = payload.get("manifest") or {}
    config = manifest.get("effective_config") or {}
    metadata = dict(manifest.get("metadata") or {})
    target, dataset = payload.get("target") or {}, payload.get("dataset") or {}
    run_id = str(run["run_id"])
    workload_kind = (config.get("workload") or {}).get("kind")
    metadata.update(
        case_id=run_id,
        model=metadata.get("model") or target.get("model") or "unknown",
        backend=metadata.get("backend") or target.get("protocol") or "unknown",
        mode=metadata.get("mode") or _legacy_mode(workload_kind),
        base_url=metadata.get("base_url") or config.get("target", {}).get("base_url"),
        dataset_type=metadata.get("dataset_type") or dataset.get("format"),
        dataset_name=metadata.get("dataset_name") or _dataset_name(config),
        run_config=_json(config),
    )
    runtime = manifest.get("runtime") or {}
    if metadata.get("software_info") is None:
        metadata["software_info"] = _json(
            {
                key: runtime[key]
                for key in ("tool_version", "python_version", "platform")
                if key in runtime
            }
        )
    if metadata.get("hardware_info") is None:
        metadata["hardware_info"] = _json(
            {key: runtime[key] for key in ("machine", "processor") if key in runtime}
        )
    for key in ("other_params", "software_info", "hardware_info"):
        if isinstance(metadata.get(key), (dict, list, tuple)):
            metadata[key] = _json(metadata[key])
    _insert(cursor, "meta_data", metadata, _META_COLUMNS, ignore=True)
    for trial in payload.get("trials", ()):
        row = _legacy_metrics(run_id, trial)
        if not row:
            continue
        cursor.execute(
            "SELECT 1 FROM `metrics_data` WHERE `case_id`=%s AND `batch`=%s "
            "AND `question_label`=%s LIMIT 1",
            (row.get("case_id"), row.get("batch"), row.get("question_label")),
        )
        if cursor.fetchone() is None:
            _insert(cursor, "metrics_data", row, _METRIC_COLUMNS)


def _legacy_metrics(run_id: str, trial: Mapping[str, object]) -> dict[str, object]:
    summary, workload = trial.get("summary") or {}, trial.get("workload_config") or {}
    total, succeeded = int(summary.get("total") or 0), int(summary.get("succeeded") or 0)
    input_mean, output_mean = summary.get("mean_input_tokens"), summary.get("mean_output_tokens")
    row: dict[str, object] = {
        "case_id": run_id,
        "question_label": workload.get("question_label") or trial.get("workload_kind") or "",
        "batch": _first(
            workload,
            "batch",
            "concurrency",
            "max_concurrency",
            "max_in_flight_requests",
            "active_sessions",
            "max_active_sessions",
            "clients",
        ),
        "request_rate": _first(workload, "request_rate", "rate"),
        "num_prompts": total,
        "completed": succeeded / total * 100 if total else 0,
        "mean_input_tokens": input_mean,
        "mean_output_tokens": output_mean,
        "total_prompt_tokens": summary.get("total_prompt_tokens")
        or _product(input_mean, succeeded),
        "total_completion_tokens": summary.get("total_completion_tokens")
        or _product(output_mean, succeeded),
        "total_cached_tokens": summary.get("total_cached_tokens"),
        "request_throughput": summary.get("request_throughput"),
        "request_goodput": (summary.get("goodput") or {}).get("rate"),
        "goodput_percentage": (summary.get("goodput") or {}).get("percentage"),
        "output_throughput": summary.get("output_token_throughput"),
        "mean_output_throughput": summary.get("mean_output_throughput"),
        "total_token_throughput": summary.get("total_token_throughput")
        or _total_throughput(summary),
    }
    for prefix, legacy in (
        ("ttft", "TTFT"),
        ("tpot", "TPOT"),
        ("itl", "ITL"),
        ("e2e", "E2EL"),
        (MetricName.DECODE_THROUGHPUT.value, MetricName.DECODE_THROUGHPUT.value),
    ):
        distribution = summary.get(prefix) or {}
        for statistic in ("mean", "std", "p50", "minimum", "maximum"):
            name = {"p50": "median", "minimum": "min", "maximum": "max"}.get(statistic, statistic)
            row[f"{name}_{legacy}"] = distribution.get(statistic)
        percentiles = (("p10", "P90"), ("p5", "P95"), ("p1", "P99")) if legacy == MetricName.DECODE_THROUGHPUT.value else (("p90", "P90"), ("p95", "P95"), ("p99", "P99"))
        row.update({f"{name}_{legacy}": distribution.get(statistic) for statistic, name in percentiles})
    return {key: _sanitize(value) for key, value in row.items() if key in _METRIC_COLUMNS}


def _insert(
    cursor,
    table: str,
    values: Mapping[str, object],
    allowed: frozenset[str],
    *,
    ignore: bool = False,
) -> None:
    row = {key: value for key, value in values.items() if key in allowed}
    if not row:
        return
    columns, placeholders = ", ".join(f"`{key}`" for key in row), ", ".join("%s" for _ in row)
    cursor.execute(
        f"{'INSERT IGNORE' if ignore else 'INSERT'} INTO `{table}` ({columns}) VALUES ({placeholders})",
        tuple(row.values()),
    )


def _dataset_name(config: Mapping[str, object]) -> str | None:
    path = (config.get("dataset") or {}).get("path")
    return str(path).rsplit("/", 1)[-1].rsplit("\\", 1)[-1] if path else None


def _first(values: Mapping[str, object], *keys: str) -> object:
    return next((values[key] for key in keys if values.get(key) is not None), None)


def _legacy_mode(kind: object) -> str:
    if kind == "fixed-concurrency":
        return "static"
    if kind in {"request-rate", "historical-replay"}:
        return "dynamic"
    if kind:
        return "multi-turn"
    return "unknown"


def _product(left: object, right: int) -> float | None:
    return float(left) * right if isinstance(left, (int, float)) else None


def _total_throughput(summary: Mapping[str, object]) -> float | None:
    rate, inp, out = (
        summary.get(key)
        for key in ("request_throughput", "mean_input_tokens", "mean_output_tokens")
    )
    return (
        rate * (inp + out)
        if all(isinstance(value, (int, float)) for value in (rate, inp, out))
        else None
    )


def _sanitize(value: object) -> object:
    return None if isinstance(value, float) and (math.isnan(value) or math.isinf(value)) else value


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


_META_COLUMNS = frozenset(
    {
        "case_id",
        "arch",
        "gpu",
        "gpu_num",
        "replicas",
        "other_params",
        "backend",
        "model",
        "mode",
        "base_url",
        "seed",
        "dataset_type",
        "dataset_name",
        "run_config",
        "software_info",
        "hardware_info",
        "env_id",
        "dataset_id",
        "model_id",
    }
)
_METRIC_COLUMNS = frozenset(
    {
        "case_id",
        "question_label",
        "batch",
        "request_rate",
        "num_prompts",
        "completed",
        "mean_input_tokens",
        "mean_output_tokens",
        "total_prompt_tokens",
        "total_completion_tokens",
        "total_cached_tokens",
        "mean_output_throughput",
        "output_throughput",
        "total_token_throughput",
        "request_throughput",
        "request_goodput",
        "goodput_percentage",
        "mean_TTFT",
        "std_TTFT",
        "median_TTFT",
        "P90_TTFT",
        "P95_TTFT",
        "P99_TTFT",
        "min_TTFT",
        "max_TTFT",
        "mean_TPOT",
        "std_TPOT",
        "median_TPOT",
        "P90_TPOT",
        "P95_TPOT",
        "P99_TPOT",
        "min_TPOT",
        "max_TPOT",
        "mean_ITL",
        "std_ITL",
        "median_ITL",
        "P90_ITL",
        "P95_ITL",
        "P99_ITL",
        "min_ITL",
        "max_ITL",
        "mean_E2EL",
        "std_E2EL",
        "median_E2EL",
        "P90_E2EL",
        "P95_E2EL",
        "P99_E2EL",
        "min_E2EL",
        "max_E2EL",
        "mean_decode_throughput",
        "std_decode_throughput",
        "median_decode_throughput",
        "P90_decode_throughput",
        "P95_decode_throughput",
        "P99_decode_throughput",
        "min_decode_throughput",
        "max_decode_throughput",
    }
)
