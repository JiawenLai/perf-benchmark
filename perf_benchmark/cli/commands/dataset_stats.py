from __future__ import annotations

import html
import json
import random
import sqlite3
from dataclasses import asdict, dataclass, field
from pathlib import Path

from perf_benchmark.core.models import ChatInput
from perf_benchmark.datasets.pipeline.serde import request_from_json
from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.config import (
    DatasetConfig,
    DatasetStatsConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    apply_dataset_stats_overrides,
    load_dataset_stats_config,
)
from perf_benchmark.cli.errors import CliInputError
from perf_benchmark.datasets.preparation import PreparedDatasetStore
from perf_benchmark.datasets.preparation.downstream import canonical_request
from perf_benchmark.datasets.preparation.loaders import LoaderError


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
    preparation: dict[str, object] = field(default_factory=dict)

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
        candidate_schema = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='workload_candidates'"
        ).fetchone()
        if candidate_schema is not None:
            reference = PreparedDatasetStore.reference(Path(store_uri).parent)
            for candidate in PreparedDatasetStore.open_candidates(reference):
                units += 1
                records = PreparedDatasetStore.open_candidate_records(
                    reference, candidate.candidate_id
                )
                first = next(records)
                request = canonical_request(first)
                input_tokens = request.expected_input_tokens
                output_tokens = (
                    request.max_output_tokens
                    or first.historical_usage.completion_tokens
                    or request.metadata.get("answer_chars")
                )
                if input_tokens is None:
                    input_tokens = _input_length(request)
                reservoirs["input_len"].add(input_tokens)
                reservoirs["output_len"].add(output_tokens)
                reservoirs["turns"].add(candidate.turn_count)
                reservoirs["system_len"].add(_system_length(request))
            return DatasetStatsReport(
                source=source,
                units=units,
                rejected=0,
                distributions={name: item.summary() for name, item in reservoirs.items()},
            )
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
    with PreparedDatasetScope.acquire(
        dataset, workload, cache_policy="run-scoped"
    ) as prepared:
        report = analyze_prepared(
            prepared.store_uri, source=source_label, max_samples=max_samples
        )
        reference = PreparedDatasetStore.reference(Path(prepared.store_uri).parent)
        journal = PreparedDatasetStore.open_journal(reference)
        rejections = tuple(PreparedDatasetStore.iter_rejections(reference))
        return DatasetStatsReport(
            report.source,
            report.units,
            prepared.manifest.rejected_count,
            report.distributions,
            {
                "counts": dict(journal.counts),
                "diagnostics": dict(journal.diagnostics),
                "source_provenance": dict(prepared.manifest.source_provenance),
                "profile_detection": [
                    asdict(item) for item in journal.profile_detections
                ],
                "rejections": {
                    "count": len(rejections),
                    "sample": [asdict(item) for item in journal.rejections],
                },
            },
        )


def standalone_stats_inputs(
    dataset_path: str | Path,
    dataset_profile: str,
    dataset_loader: str | None = None,
    *,
    unit_kind: str = "independent",
    work_dir: str | Path | None = None,
):
    path = Path(dataset_path).resolve()
    dataset = DatasetConfig(
        path=path,
        loader=dataset_loader,
        profile=dataset_profile,
        conversation_partition=(
            {"kind": "conversation-key"} if unit_kind == "session" else None
        ),
        work_dir=(
            path.parent / ".perf-benchmark-stats-work"
            if work_dir is None
            else Path(work_dir).resolve()
        ),
    )
    workload = _workload_for_unit_kind(unit_kind)
    return dataset, workload


def run_stats(args) -> int:
    try:
        if args.config:
            direct = _stats_direct_overrides(args)
            config = load_dataset_stats_config(
                args.config,
                overrides=args.set,
                direct_overrides=direct,
            )
            dataset = config.dataset
            workload = config.workload if args.unit_kind is None else _workload_for_unit_kind(args.unit_kind)
        elif args.dataset_path:
            if not args.dataset_profile:
                raise ValueError("direct stats requires --dataset-profile")
            dataset, workload = standalone_stats_inputs(
                args.dataset_path,
                args.dataset_profile,
                args.dataset_loader,
                unit_kind=args.unit_kind or "independent",
                work_dir=args.work_dir,
            )
            direct = _stats_direct_overrides(args)
            direct_config = apply_dataset_stats_overrides(
                DatasetStatsConfig(dataset=dataset, workload=workload),
                overrides=args.set,
                direct_overrides=direct,
            )
            dataset, workload = direct_config.dataset, direct_config.workload
        else:
            raise ValueError("stats requires --config or --dataset-path")
        report = prepare_and_analyze(dataset, workload, max_samples=args.max_samples)
    except (ValueError, LoaderError) as error:
        raise CliInputError(str(error)) from error
    if args.output and not args.no_html:
        render_html(report, args.output, title=f"Dataset statistics: {report.source}")
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    return 0


def _stats_direct_overrides(args) -> list[tuple[str, object]]:
    return [
        (path, value)
        for path, value in (
            ("dataset.path", args.dataset_path),
            ("dataset.loader", args.dataset_loader),
            ("dataset.profile", args.dataset_profile),
            ("dataset.work_dir", args.work_dir),
        )
        if value is not None
    ]


def _workload_for_unit_kind(unit_kind: str):
    if unit_kind == "independent":
        return FixedConcurrencyConfig(concurrency=1)
    if unit_kind != "session":
        raise ValueError(f"unknown canonical unit kind: {unit_kind!r}")
    return FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context={"kind": "recorded"},
    )


def _dataset_source_label(dataset) -> str:
    return str(dataset.path)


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
