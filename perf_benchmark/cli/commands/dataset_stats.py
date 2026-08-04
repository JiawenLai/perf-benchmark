from __future__ import annotations

import html
import json
import random
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path

from perf_benchmark.core.models import ChatInput
from perf_benchmark.datasets.pipeline.serde import request_from_json
from perf_benchmark.application import prepare_dataset
from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.config import (
    DatasetConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    load_effective_config,
)
from perf_benchmark.application.tokenization import resolve_dataset_tokenizer


@dataclass(frozen=True, slots=True)
class DistributionSummary:
    count: int
    sampled: int
    minimum: int | None
    maximum: int | None
    mean: float | None
    p50: float | None
    p90: float | None
    p99: float | None

@dataclass(frozen=True, slots=True)
class DatasetStatsReport:
    source: str
    units: int
    rejected: int
    distributions: dict[str, DistributionSummary]

class _Reservoir:
    def __init__(self, limit: int, seed: int = 2024) -> None:
        if limit <= 0:
            raise ValueError("stats max_samples must be positive")
        self.limit = limit
        self.values: list[int] = []
        self.count = 0
        self.total = 0
        self.minimum: int | None = None
        self.maximum: int | None = None
        self.random = random.Random(seed)

    def add(self, value: object) -> None:
        if value is None:
            return
        value = int(value)
        self.count += 1
        self.total += value
        self.minimum = value if self.minimum is None else min(self.minimum, value)
        self.maximum = value if self.maximum is None else max(self.maximum, value)
        if len(self.values) < self.limit:
            self.values.append(value)
            return
        index = self.random.randrange(self.count)
        if index < self.limit:
            self.values[index] = value

    def summary(self) -> DistributionSummary:
        values = sorted(self.values)
        return DistributionSummary(
            self.count,
            len(values),
            self.minimum,
            self.maximum,
            None if not self.count else self.total / self.count,
            _quantile(values, 0.50),
            _quantile(values, 0.90),
            _quantile(values, 0.99),
        )


def analyze_prepared(
    store_uri: str | Path,
    *,
    source: str = "",
    max_samples: int = 100_000,
) -> DatasetStatsReport:
    reservoirs = {
        name: _Reservoir(max_samples, seed=2024 + index)
        for index, name in enumerate(("input_len", "output_len", "turns", "system_len"))
    }
    units = 0
    with sqlite3.connect(store_uri) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT u.kind, u.input_tokens, u.output_tokens, u.turn_count,
                   u.request_json, t.request_json AS first_turn_json
            FROM workload_units u
            LEFT JOIN workload_turns t
              ON t.unit_id = u.unit_id AND t.ordinal = 0
            ORDER BY u.source_rank, u.unit_id
            """
        )
        for row in rows:
            units += 1
            input_tokens = row["input_tokens"]
            output_tokens = row["output_tokens"]
            turns = row["turn_count"] or 1
            request_json = row["request_json"] or row["first_turn_json"]
            if request_json:
                try:
                    request = request_from_json(request_json)
                    if input_tokens is None:
                        input_tokens = request.expected_input_tokens
                    if output_tokens is None:
                        output_tokens = request.max_output_tokens or request.metadata.get(
                            "answer_chars"
                        )
                    if input_tokens is None:
                        input_tokens = _input_length(request)
                    system_len = _system_length(request)
                    reservoirs["system_len"].add(system_len)
                except (TypeError, ValueError, KeyError, json.JSONDecodeError):
                    pass
            reservoirs["input_len"].add(input_tokens)
            reservoirs["output_len"].add(output_tokens)
            reservoirs["turns"].add(turns)
    return DatasetStatsReport(
        source=source,
        units=units,
        rejected=0,
        distributions={name: item.summary() for name, item in reservoirs.items()},
    )


def prepare_and_analyze(dataset, workload, *, max_samples: int = 100_000) -> DatasetStatsReport:
    source_label = _dataset_source_label(dataset)
    pipeline, config, prepared = prepare_dataset(
        dataset, workload, cache_policy="run-scoped"
    )
    scope = PreparedDatasetScope(pipeline, prepared, config)
    try:
        report = analyze_prepared(
            prepared.store_uri, source=source_label, max_samples=max_samples
        )
        return DatasetStatsReport(
            report.source, report.units, prepared.manifest.rejected_count, report.distributions
        )
    finally:
        scope.release()


def standalone_stats_inputs(dataset_path: str | Path, dataset_adapter: str):
    path = Path(dataset_path).resolve()
    dataset = DatasetConfig(
        path=path,
        adapter={"kind": dataset_adapter},
        work_dir=path.parent / ".perf-benchmark-stats-work",
    )
    if dataset_adapter in {
        "sharegpt-multi",
        "mt-bench",
        "loogle",
        "openai-conversation",
    }:
        workload = FixedActiveSessionsConfig(
            active_sessions=1,
            max_in_flight_requests=1,
            think_time={"kind": "zero"},
            context=(
                {"kind": "append-actual-output"}
                if dataset_adapter == "mt-bench"
                else {"kind": "recorded"}
            ),
        )
    else:
        workload = FixedConcurrencyConfig(concurrency=1)
    return dataset, workload


def run_stats(args) -> int:
    if args.config:
        config = load_effective_config(args.config)
        dataset = resolve_dataset_tokenizer(config.dataset, config.target.model)
        workload = config.workload
    elif args.dataset_path:
        dataset, workload = standalone_stats_inputs(args.dataset_path, args.dataset_adapter)
    else:
        raise SystemExit("stats requires --config or --dataset-path")
    report = prepare_and_analyze(dataset, workload, max_samples=args.max_samples)
    if args.output and not args.no_html:
        render_html(report, args.output, title=f"Dataset statistics: {report.source}")
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    return 0


def _dataset_source_label(dataset) -> str:
    source = dataset.huggingface
    if source is None:
        return str(dataset.path)
    return (
        f"hf://{source.dataset}/{source.subset or '-'}/{source.split}"
        f"@{source.revision}"
    )


def render_html(
    report: DatasetStatsReport, output: str | Path, *, title: str = "Dataset statistics"
) -> Path:
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    rows = "".join(
        "<tr>"
        + "".join(
            f"<td>{html.escape(str(value))}</td>"
            for value in (
                name,
                data.count,
                data.sampled,
                data.minimum,
                data.maximum,
                _number(data.mean),
                _number(data.p50),
                _number(data.p90),
                _number(data.p99),
            )
        )
        + "</tr>"
        for name, data in report.distributions.items()
    )
    body = (
        "<!doctype html><meta charset='utf-8'><title>"
        + html.escape(title)
        + "</title><h1>"
        + html.escape(title)
        + "</h1><p>source="
        + html.escape(report.source)
        + f"; units={report.units}; rejected={report.rejected}</p>"
        "<table><thead><tr><th>metric</th><th>count</th><th>sampled</th>"
        "<th>min</th><th>max</th><th>mean</th><th>p50</th><th>p90</th><th>p99</th>"
        "</tr></thead><tbody>" + rows + "</tbody></table>"
    )
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(body, encoding="utf-8")
    temporary.replace(destination)
    return destination


def _quantile(values: list[int], fraction: float) -> float | None:
    if not values:
        return None
    index = min(len(values) - 1, int(round((len(values) - 1) * fraction)))
    return float(values[index])


def _system_length(request) -> int | None:
    if not isinstance(request.input, ChatInput):
        return None
    for message in request.input.messages:
        if message.role == "system":
            return len(_content_text(message.content))
    return None


def _input_length(request) -> int | None:
    value = request.input
    if isinstance(value, ChatInput):
        return sum(len(_content_text(message.content)) for message in value.messages)
    for name in ("prompt", "query", "texts"):
        content = getattr(value, name, None)
        if isinstance(content, str):
            return len(content)
        if isinstance(content, tuple):
            return sum(len(str(item)) for item in content)
    return None


def _content_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(str(item.get("text", "")) for item in content if isinstance(item, dict))
    return "" if content is None else str(content)


def _number(value: object) -> str:
    return "" if value is None else f"{value:g}" if isinstance(value, float) else str(value)
