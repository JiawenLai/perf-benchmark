"""Public-contract conformance and replaceability test for all eight Stages."""

from operator import setitem
from hashlib import sha256
from typing import Any, cast
from perf_benchmark.pipeline.contracts.executor import PreparedAttempt

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from time import perf_counter_ns
from types import MappingProxyType

import pyarrow as pa
import pytest

from perf_benchmark.pipeline.context import (
    ExecutorContext,
    ExporterContext,
    LoaderContext,
    SaverContext,
    SchedulerContext,
)
from perf_benchmark.pipeline.contracts import (
    AttemptInput,
    AttemptResult,
    ExecutorPlugin,
    ExecutorTrial,
    ExportResult,
    LoadProfile,
    LoaderPlugin,
    MetricUpdate,
    MetricsCapabilities,
    MetricsBackend,
    NormalizationPlugin,
    ResourceLimits,
    ResultReader,
    SaverArtifact,
    SaverBackend,
    SchedulerPlugin,
    SelectionResult,
    SelectorPlugin,
    SOURCE_ORDER_COLUMN,
    StopPlan,
    TrialFact,
    TrialMetricReport,
    TrialPlan,
    TurnDraft,
    TurnRequestFacts,
)
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.pipeline.results.measurement import AttemptFact, OccupancyFact, SessionFact
from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.pipeline.scheduling.mechanics import StandardTurnStrategy, parse_common_settings, run_workload


class _RawSource:
    schema = pa.schema([pa.field("prompt", pa.string(), nullable=False)])
    fingerprint = sha256(pa.RecordBatch.from_pylist([{"prompt": "hello"}], schema=schema).serialize().to_pybytes()).hexdigest()

    def batches(self):
        yield pa.RecordBatch.from_pylist([{"prompt": "hello"}], schema=self.schema)

    async def close(self) -> None:
        pass


class _Loader(LoaderPlugin):
    def __init__(self, settings: Mapping[str, object]) -> None:
        self.settings = settings

    async def open(self, ctx: LoaderContext) -> _RawSource:
        assert isinstance(ctx, LoaderContext)
        return _RawSource()


class _Normalization(NormalizationPlugin):
    def __init__(self, settings: Mapping[str, object]) -> None:
        self.settings = settings

    def normalize_batch(self, batch: pa.RecordBatch):
        source_order = int(batch.column(SOURCE_ORDER_COLUMN)[0].as_py())
        yield TurnDraft(
            "session",
            "turn",
            0,
            {"prompt": "hello"},
            1,
            1,
            requested_output_tokens=1,
            source_order=source_order,
        )


class _Selector(SelectorPlugin):
    def __init__(self, settings: Mapping[str, object]) -> None:
        self.settings = settings

    def select(self, table: pa.Table) -> SelectionResult:
        assert table.num_rows == 1
        return SelectionResult(pa.array([0], type=pa.int64()))


@dataclass(slots=True)
class _Prepared:
    input: AttemptInput
    request_facts: TurnRequestFacts


class _ExecutorRuntime:
    async def prepare(self) -> None:
        pass

    async def prepare_attempt(self, value: AttemptInput) -> PreparedAttempt:
        return _Prepared(value, TurnRequestFacts(1))

    async def execute_attempt(self, prepared: PreparedAttempt, signal) -> AttemptResult:
        del signal
        return AttemptResult(
            prepared.input.turn.id,
            prepared.input.attempt,
            request_facts=prepared.request_facts,
        )

    async def release(self, prepared: PreparedAttempt) -> None:
        del prepared

    async def close_session(self, session_id: str) -> None:
        del session_id

    async def close(self) -> None:
        pass


class _Executor(ExecutorPlugin):
    def __init__(self, settings: Mapping[str, object]) -> None:
        self.settings = settings

    async def create_runtime(
        self,
        trial: ExecutorTrial,
        ctx: ExecutorContext,
    ) -> _ExecutorRuntime:
        assert trial.id
        assert isinstance(ctx, ExecutorContext)
        return _ExecutorRuntime()


class _Scheduler(SchedulerPlugin):
    def __init__(self, settings: Mapping[str, object]) -> None:
        self.settings = settings

    async def schedule(self, trials, ctx: SchedulerContext) -> None:
        assert isinstance(ctx, SchedulerContext)
        assert ctx.seed == 73
        plan = TrialPlan(
            "contract-trial",
            StopPlan(session_count=1),
            ResourceLimits(1, 1, 1),
            LoadProfile(
                "contract",
                target_concurrency=1,
                max_active_sessions=1,
                max_concurrency=1,
            ),
        )
        strategy = StandardTurnStrategy(self.settings, plan, perf_counter_ns(), seed=ctx.seed, reuse_session_arrival=False)
        async with trials.open(plan, strategy) as execution:
            await run_workload(execution, strategy, plan, ctx, expected_turns=1)


class _MetricsBackend(MetricsBackend):
    def open(self) -> None:
        pass

    def consume(self, facts):
        updates = []
        for fact in facts:
            if isinstance(fact, OccupancyFact):
                continue
            if isinstance(fact, AttemptFact):
                scope, attempt = "attempt", fact.attempts
            else:
                scope, attempt = ("session" if isinstance(fact, SessionFact) else "turn"), 0
            updates.append(MetricUpdate(scope, fact.id, {}, attempt))
        return tuple(updates)

    def finalize_trial(self, fact: TrialFact) -> TrialMetricReport:
        assert fact.scheduling.completed_sessions == 1
        return TrialMetricReport((), (), {}, {})

    def release_trial(self, trial_id: str) -> None:
        assert trial_id

    def finalize_run(self, run_id: str):
        assert run_id
        return ()

    def close(self) -> None:
        pass


class _Metrics:
    def __init__(self, settings: Mapping[str, object]) -> None:
        self.settings = settings

    def create_backend(self, *, seed: int) -> _MetricsBackend:
        assert seed == 73
        return _MetricsBackend()

    def describe(self):
        return MetricsCapabilities((), ())


class _Reader(ResultReader):
    def run_record(self, run_id):
        raise AssertionError("unexpected full Run read")

    def measurements(self, run_id, *, scope, scope_id):
        raise AssertionError("unexpected measurement read")

    def request_page(self, run_id, **kwargs):
        raise AssertionError("unexpected request read")

    def grouped_metrics(self, run_id, trial_id):
        raise AssertionError("unexpected grouped metric read")

    def metric_series(self, run_id, **kwargs):
        raise AssertionError("unexpected time series read")

    def sweep_records(self, run_id):
        raise AssertionError("unexpected sweep read")


    def __init__(self, run) -> None:
        self.run = run

    @property
    def location(self) -> str:
        return "memory://conformance"

    def summary(self, run_id: str):
        assert run_id == self.run.id
        return {
            "run_id": self.run.id,
            "name": self.run.name,
            "status": self.run.status,
            "error": self.run.error,
            "trial_count": 1,
            "session_count": 1,
            "turn_count": 1,
            "metric_count": 0,
        }

    def trials(self, run_id: str):
        assert run_id == self.run.id
        return ()

    def run_ids(self):
        return (self.run.id,)

    def iter_turn_records(self, run_id: str):
        assert run_id == self.run.id
        return ()

    def iter_attempt_records(self, run_id: str):
        assert run_id == self.run.id
        return ()

    def metric_windows(self, run_id: str, *, scope: str, scope_id: str):
        assert run_id == self.run.id and scope and scope_id
        return ()

    def metric_points(
        self,
        run_id: str,
        *,
        scope: str,
        scope_id: str,
        window: str,
        names=None,
    ):
        assert run_id == self.run.id and scope and scope_id and window
        del names
        return {}

    def read_updates(self, cursor=None, limit=500):
        raise NotImplementedError("the conformance exporter does not read incremental changes")

    def comparison_points(self, run_id: str):
        assert run_id == self.run.id
        return ()


class _SaverBackend(SaverBackend):
    artifact = SaverArtifact("results", "memory://conformance")

    def __init__(self) -> None:
        self.records = []

    def open(self) -> None:
        pass

    def write_batch(self, records: Sequence[object]) -> None:
        self.records.extend(records)

    def finalize(self, run) -> _Reader:
        assert self.records
        return _Reader(run)

    def close(self) -> None:
        pass


class _Saver:
    def __init__(self, settings: Mapping[str, object]) -> None:
        self.settings = settings

    def create_backend(self, run, ctx: SaverContext) -> _SaverBackend:
        assert run.id
        assert isinstance(ctx, SaverContext)
        return _SaverBackend()


class _Exporter:
    def __init__(self, settings: Mapping[str, object]) -> None:
        self.settings = settings

    async def export(
        self,
        run_id: str,
        results: ResultReader,
        ctx: ExporterContext,
    ) -> ExportResult:
        assert isinstance(ctx, ExporterContext)
        assert results.summary(run_id)["status"] == "succeeded"
        return ExportResult()


_PLUGINS = {
    "loader": _Loader,
    "normalization": _Normalization,
    "selector": _Selector,
    "executor": _Executor,
    "scheduler": _Scheduler,
    "metrics": _Metrics,
    "saver": _Saver,
    "exporter": _Exporter,
}


def _runtime_settings(stage: str) -> dict[str, object]:
    if stage != "scheduler":
        return {}
    return parse_common_settings({
        "retry": {"max_attempts": 1, "delay_s": 0},
        "control": {},
        "continue_on_cancel": False,
        "retain_partial": False,
    }, allowed=set())


@pytest.mark.parametrize("replacement_stage", StageRegistry.STAGES)
async def test_each_stage_can_be_replaced_through_only_its_public_contract(
    tmp_path,
    replacement_stage,
):
    registry = StageRegistry()
    constructed = []

    def baseline_parser(stage):
        def parse(settings):
            if settings:
                raise ValueError(f"{stage} baseline accepts no private settings")
            return _runtime_settings(stage)

        return parse

    def factory(stage, name):
        def create(settings):
            constructed.append((stage, name, settings))
            return _PLUGINS[stage](settings)

        return create

    for stage in StageRegistry.STAGES:
        name = "console" if stage == "exporter" else "baseline"
        registry.register(
            stage=stage,
            name=name,
            description=f"minimal {stage} public-contract implementation",
            settings_parser=baseline_parser(stage),
        )(factory(stage, name))

    private_key = f"{replacement_stage}_private_contract"
    replacement_name = f"external-{replacement_stage}-probe"

    def replacement_parser(settings):
        if set(settings) != {private_key} or settings[private_key] != ["accepted"]:
            raise ValueError(f"{replacement_stage} private settings are invalid")
        return {
            **_runtime_settings(replacement_stage),
            "probe": {private_key: list(settings[private_key])},
        }

    registry.register(
        stage=replacement_stage,
        name=replacement_name,
        description="unfamiliar third-party conformance probe",
        settings_parser=replacement_parser,
    )(factory(replacement_stage, replacement_name))

    config: dict[str, Any] = {
        "seed": 73,
        "logging": {"level": "WARNING"},
        "pipeline": {
            stage: {"plugin": "baseline"}
            for stage in StageRegistry.STAGES[:-1]
        },
    }
    config["pipeline"]["exporter"] = {}
    replacement = {"plugin": replacement_name, "settings": {private_key: ["accepted"]}}
    if replacement_stage == "exporter":
        config["pipeline"]["exporter"] = {"plugins": [replacement]}
    else:
        config["pipeline"][replacement_stage] = replacement

    run = await Coordinator(registry).execute(config, base_dir=tmp_path)

    assert run.status == "succeeded"
    assert run.metadata["seed"] == 73
    assert all(run.event_counts[f"{stage}.completed"] == 1 for stage in StageRegistry.STAGES)
    selected = [
        settings
        for stage, name, settings in constructed
        if (stage, name) == (replacement_stage, replacement_name)
    ]
    assert len(selected) == 1
    frozen = selected[0]
    assert isinstance(frozen, MappingProxyType)
    assert frozen["probe"][private_key] == ("accepted",)
    with pytest.raises(TypeError):
        setitem(cast(dict, frozen), "new", "forbidden")
    with pytest.raises(TypeError):
        frozen["probe"]["new"] = "forbidden"
    assert all(
        "probe" not in settings
        for stage, _, settings in constructed
        if stage != replacement_stage
    )
    expected = [
        (stage, replacement_name if stage == replacement_stage else "baseline")
        for stage in StageRegistry.STAGES[:-1]
    ]
    expected.append(("exporter", "console"))
    if replacement_stage == "exporter":
        expected.append(("exporter", replacement_name))
    assert sorted((stage, name) for stage, name, _ in constructed) == sorted(expected)
