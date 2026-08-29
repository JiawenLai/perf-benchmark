from __future__ import annotations

import html
import hashlib
import json
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path

from perf_benchmark.core.models import ChatInput
from perf_benchmark.application.preparation.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.preparation.dataset_preparation import (
    resolve_dataset_preparation_route,
    resolve_dataset_profile_binding,
)
from perf_benchmark.config import (
    DatasetConfig,
    DatasetStatsConfig,
    apply_dataset_stats_overrides,
    load_dataset_stats_config,
)
from perf_benchmark.scheduling.specs import FixedActiveSessionsConfig, FixedConcurrencyConfig
from perf_benchmark.cli.errors import CliInputError
from perf_benchmark.datasets.preparation import PreparedDatasetStore
from perf_benchmark.datasets.preparation.construction import canonical_request
from perf_benchmark.datasets.preparation.generation import derive_generation_seed
from perf_benchmark.datasets.preparation.loaders import LoaderError
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction
from perf_benchmark.core.models import WorkloadView
from perf_benchmark.datasets.preparation.analysis import build_analysis_artifact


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
    session_population: int = 0
    missing: dict[str, int] = field(default_factory=dict)
    analysis: dict[str, object] = field(default_factory=dict)

    def analysis_artifact(self) -> dict[str, object]:
        """Return the versioned analyzer hand-off consumed by generators."""
        return build_analysis_artifact(self)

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
    global_seed: int,
    workload_view: WorkloadView = WorkloadView.REQUEST,
    max_samples: int = 100_000,
) -> DatasetStatsReport:
    metric_names = (
        "input_len",
        "output_len",
        "turns",
        "system_len",
        "system_prompt_count",
        "first_turn_len",
        "turn_growth",
    )
    reservoirs = {
        name: _Reservoir(
            max_samples,
            seed=derive_generation_seed(global_seed, "dataset-stats", name),
        )
        for index, name in enumerate(metric_names)
    }
    units = 0
    session_keys: set[str] = set()
    missing = {name: 0 for name in ("input_len", "output_len", "system_len")}
    digest = hashlib.sha256()
    reference = PreparedDatasetStore.reference(Path(store_uri))
    construction = WorkloadConstruction(workload_view)
    for candidate in PreparedDatasetStore.open_candidates(reference, construction):
        units += 1
        records = PreparedDatasetStore.open_candidate_records(
            reference, construction, candidate.candidate_id
        )
        input_lengths: list[int | None] = []
        first = True
        system_count = 0
        for record in records:
            if record.session_key:
                session_keys.add(record.session_key)
            request = canonical_request(record)
            input_tokens = request.expected_input_tokens
            if input_tokens is None:
                input_tokens = _input_length(request)
            output_tokens = (
                request.max_output_tokens
                or record.historical_usage.completion_tokens
                or request.metadata.get("answer_chars")
            )
            system_len = _system_length(request)
            system_count += _system_prompt_count(request)
            input_lengths.append(input_tokens)
            reservoirs["input_len"].add(input_tokens)
            reservoirs["output_len"].add(output_tokens)
            reservoirs["system_len"].add(system_len)
            if input_tokens is None:
                missing["input_len"] += 1
            if output_tokens is None:
                missing["output_len"] += 1
            if system_len is None:
                missing["system_len"] += 1
            digest.update(
                f"{record.source_request_id}\0{input_tokens}\0{output_tokens}\0{system_len}\n".encode()
            )
            if first:
                reservoirs["first_turn_len"].add(input_tokens)
                first = False
        reservoirs["system_prompt_count"].add(system_count)
        reservoirs["turns"].add(candidate.turn_count)
        for previous, current in zip(input_lengths, input_lengths[1:]):
            if previous is not None and current is not None:
                reservoirs["turn_growth"].add(current - previous)
    report = DatasetStatsReport(
        source=source,
        units=units,
        rejected=0,
        distributions={name: item.summary() for name, item in reservoirs.items()},
        session_population=len(session_keys) if session_keys else units,
        missing={name: value for name, value in missing.items() if value},
        analysis={
            "algorithm": "dataset-stats-v2",
            "config": {"max_samples": max_samples, "workload_view": workload_view.value},
            "input_fingerprint": digest.hexdigest(),
            "plugin_identity": "canonical-dataset-profile",
            "features": tuple(metric_names),
        },
    )
    report.analysis["artifact_identity"] = report.analysis_artifact()["artifact_identity"]
    return report


def prepare_and_analyze(
    dataset, workload, *, global_seed: int, max_samples: int = 100_000
) -> DatasetStatsReport:
    source_label = _dataset_source_label(dataset)
    binding = resolve_dataset_profile_binding(dataset)
    with PreparedDatasetScope.acquire(
        dataset,
        workload,
        global_seed=global_seed,
        route=resolve_dataset_preparation_route(
            dataset, workload, profile_binding=binding
        ),
        cache_policy="run-scoped",
    ) as prepared:
        report = analyze_prepared(
            prepared.store_uri,
            source=source_label,
            global_seed=global_seed,
            workload_view=prepared.workload_view,
            max_samples=max_samples,
        )
        reference = PreparedDatasetStore.reference(Path(prepared.store_uri))
        ledger = PreparedDatasetStore.open_ledger(reference)
        rejections = tuple(PreparedDatasetStore.iter_rejections(reference))
        final_report = DatasetStatsReport(
            report.source,
            report.units,
            prepared.facts.rejected_count,
            report.distributions,
            {
                "counts": dict(ledger.counts),
                "diagnostics": dict(ledger.diagnostics),
                "source_provenance": dict(prepared.facts.source_provenance),
                "rejections": {
                    "count": len(rejections),
                    "sample": [asdict(item) for item in ledger.rejections],
                },
            },
            report.session_population,
            report.missing,
            {
                **report.analysis,
                "plugin_identity": prepared.facts.profile_identity,
            },
        )
        final_report.analysis["artifact_identity"] = final_report.analysis_artifact()[
            "artifact_identity"
        ]
        return final_report


def standalone_stats_inputs(
    dataset_path: str | Path,
    dataset_profile: str,
    *,
    unit_kind: str = "independent",
    work_dir: str | Path | None = None,
):
    path = Path(dataset_path).resolve()
    dataset = DatasetConfig(
        path=path,
        profile=dataset_profile,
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
            global_seed = config.seed
            workload = _workload_for_unit_kind(
                args.unit_kind or config.unit_kind
            )
        elif args.dataset_path:
            if not args.dataset_profile:
                raise ValueError("direct stats requires --dataset-profile")
            dataset, workload = standalone_stats_inputs(
                args.dataset_path,
                args.dataset_profile,
                unit_kind=args.unit_kind or "independent",
                work_dir=args.work_dir,
            )
            direct = _stats_direct_overrides(args)
            direct_config = apply_dataset_stats_overrides(
                DatasetStatsConfig(
                    dataset=dataset,
                    unit_kind=args.unit_kind or "independent",
                ),
                overrides=args.set,
                direct_overrides=direct,
            )
            dataset = direct_config.dataset
            global_seed = direct_config.seed
            workload = _workload_for_unit_kind(direct_config.unit_kind)
        else:
            raise ValueError("stats requires --config or --dataset-path")
        report = prepare_and_analyze(
            dataset,
            workload,
            global_seed=global_seed,
            max_samples=args.max_samples,
        )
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


def _system_prompt_count(request) -> int:
    if not isinstance(request.input, ChatInput):
        return 0
    return sum(message.role == "system" for message in request.input.messages)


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
