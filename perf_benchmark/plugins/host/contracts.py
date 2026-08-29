"""Chassis-owned contract values for the public Plugin Definition seam."""

from __future__ import annotations

from dataclasses import dataclass
from copy import deepcopy
from types import MappingProxyType
from pathlib import Path
from collections.abc import Callable, Mapping
from typing import Protocol
from pydantic import BaseModel
from perf_benchmark.config.models import (
    DatasetConfig,
    RequestRetryConfig,
    ResponseCancellationConfig,
    TargetConfig,
    TrialPlannerPluginConfig,
    WarmupPlannerPluginConfig,
)
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.corpus import InputKind
from perf_benchmark.core.freeze import copy_value
from perf_benchmark.scheduling.specs import (
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    HistoricalReplayConfig,
    RequestRateConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.core.models import ExhaustionPolicy

SchedulingWorkload = (
    FixedConcurrencyConfig
    | RequestRateConfig
    | HistoricalReplayConfig
    | FixedActiveSessionsConfig
    | SessionRequestRateConfig
)


class HostContract(Protocol):
    """Marker for Chassis-owned typed values returned by Plugin factories."""


@dataclass(frozen=True, slots=True)
class DefinitionCompileContext:
    fact_store_database: Path


@dataclass(frozen=True, slots=True)
class DatasetCapabilities:
    input_kinds: tuple[InputKind, ...]
    unit_kinds: tuple[str, ...]
    media_kinds: tuple[str, ...] = ()
    allows_rejections: bool = False
    tokenizer_required: bool = False
    tokenizer_supported: bool = False
    live_text_continuation: bool = False

    def __post_init__(self) -> None:
        input_kinds = tuple(self.input_kinds)
        unit_kinds = tuple(self.unit_kinds)
        media_kinds = tuple(self.media_kinds)
        if not input_kinds or any(not isinstance(value, InputKind) for value in input_kinds):
            raise ValueError("Dataset capability input kinds must use InputKind")
        if not unit_kinds or any(value not in {"independent", "session"} for value in unit_kinds):
            raise ValueError("Dataset capability unit kind is invalid")
        if any(value not in {"image", "audio", "video"} for value in media_kinds):
            raise ValueError("Dataset capability media kind is invalid")
        if any(len(values) != len(set(values)) for values in (input_kinds, unit_kinds, media_kinds)):
            raise ValueError("Dataset capabilities must not contain duplicate values")
        object.__setattr__(self, "input_kinds", input_kinds)
        object.__setattr__(self, "unit_kinds", unit_kinds)
        object.__setattr__(self, "media_kinds", media_kinds)

    def as_dict(self) -> dict[str, object]:
        return {
            "input_kinds": [value.value for value in self.input_kinds],
            "unit_kinds": list(self.unit_kinds),
            "media_kinds": list(self.media_kinds),
            "allows_rejections": self.allows_rejections,
            "tokenizer_required": self.tokenizer_required,
            "tokenizer_supported": self.tokenizer_supported,
            "live_text_continuation": self.live_text_continuation,
        }


@dataclass(frozen=True, slots=True)
class DatasetProvider:
    """Complete preparation capability supplied by one Dataset Plugin."""

    config: DatasetConfig
    capabilities: DatasetCapabilities | None = None
    create_normalizer: Callable[[], object] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.config, DatasetConfig):
            raise TypeError("Dataset Provider config must use DatasetConfig")
        if (self.capabilities is None) != (self.create_normalizer is None):
            raise ValueError(
                "source-backed Dataset Providers require capabilities and a normalizer factory"
            )


@dataclass(frozen=True, slots=True)
class ClientHealthContract:
    """Client-side health observation policy and provenance envelope."""

    configuration: Mapping[str, object]
    authority: str = "diagnostic"


@dataclass(frozen=True, slots=True)
class TargetDiagnosticsContract:
    """Optional target diagnostics integration identity and failure state."""

    plugin: str
    version: str
    configuration: Mapping[str, object]
    authority: str = "diagnostic"


@dataclass(frozen=True, slots=True)
class HostTelemetryContract:
    """Host/GPU telemetry sampling identity, separate from benchmark facts."""

    sampler: str
    sampling_window: str
    authority: str = "diagnostic"


@dataclass(frozen=True, slots=True)
class WorkloadCompilation:
    """Frozen output of one complete Workload Plugin.

    The Chassis may retain the normalized trial planner configuration for
    preparation, but execution consumes ``workload`` and the private
    component manifest produced here.  No runtime path needs to reopen the
    Plugin instance or reinterpret its raw configuration.
    """

    workload: SchedulingWorkload
    trials: TrialPlannerPluginConfig
    warmup: WarmupPlannerPluginConfig | None
    cancel: ResponseCancellationConfig | None
    retry: RequestRetryConfig | None
    component_manifest: tuple[Mapping[str, object], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(
            self.workload,
            (
                FixedConcurrencyConfig,
                RequestRateConfig,
                HistoricalReplayConfig,
                FixedActiveSessionsConfig,
                SessionRequestRateConfig,
            ),
        ):
            raise TypeError("workload must be a typed SchedulingWorkload")
        object.__setattr__(
            self,
            "component_manifest",
            tuple(copy_value(item, frozen=True) for item in self.component_manifest),
        )

    def freeze(self) -> "FrozenWorkloadCompilation":
        return FrozenWorkloadCompilation(
            workload=FrozenModel(self.workload),
            trials=FrozenModel(self.trials),
            warmup=None if self.warmup is None else FrozenModel(self.warmup),
            cancel=None if self.cancel is None else FrozenModel(self.cancel),
            retry=None if self.retry is None else FrozenModel(self.retry),
            component_manifest=copy_value(self.component_manifest, frozen=True),
            _identity=copy_value(self.identity, frozen=True),
        )

    @property
    def identity(self) -> Mapping[str, object]:
        return copy_value(
            {
                "workload": self.workload.model_dump(mode="json"),
                "trials": self.trials.model_dump(mode="json"),
                "warmup": None if self.warmup is None else self.warmup.model_dump(mode="json"),
                "cancel": None if self.cancel is None else self.cancel.model_dump(mode="json"),
                "retry": None if self.retry is None else self.retry.model_dump(mode="json"),
                "components": [copy_value(item, frozen=False) for item in self.component_manifest],
            },
            frozen=True,
        )


class FrozenModel:
    __slots__ = ("_values", "_dump")

    def __init__(self, model: BaseModel) -> None:
        snapshot = model.model_copy(deep=True)
        object.__setattr__(
            self,
            "_values",
            MappingProxyType(
                {
                    name: _freeze_value(getattr(snapshot, name))
                    for name in type(snapshot).model_fields
                }
            ),
        )
        object.__setattr__(self, "_dump", snapshot.model_dump(mode="json"))

    def __getattr__(self, name: str):
        try:
            return self._values[name]
        except KeyError as error:
            raise AttributeError(name) from error

    def model_dump(self, *args, **kwargs):
        return deepcopy(self._dump)


def _freeze_value(value):
    if isinstance(value, BaseModel):
        return FrozenModel(value)
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze_value(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_value(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze_value(item) for item in value)
    return deepcopy(value)


@dataclass(frozen=True, slots=True)
class FrozenWorkloadCompilation:
    workload: FrozenModel
    trials: FrozenModel
    warmup: FrozenModel | None
    cancel: FrozenModel | None
    retry: FrozenModel | None
    component_manifest: tuple[Mapping[str, object], ...]
    _identity: Mapping[str, object]

    @property
    def identity(self) -> Mapping[str, object]:
        return copy_value(self._identity, frozen=True)


def canonical_workload_from_trials(trials: TrialPlannerPluginConfig) -> SchedulingWorkload:
    """Normalize Chassis trial planner input into the Runtime workload type."""

    exhaustion = (
        ExhaustionPolicy.CYCLE
        if trials.allocation.on_exhaustion == "cycle"
        else ExhaustionPolicy.STOP
    )
    if trials.kind == "closed-loop":
        return FixedConcurrencyConfig(
            concurrency=max(trials.concurrencies),
            duration_s=trials.max_duration_seconds,
            on_exhaustion=ExhaustionPolicy.STOP,
        )
    if trials.kind == "open-loop":
        cap = trials.safety_cap if trials.safety_cap is not None else "unlimited"
        return RequestRateConfig(
            request_rate=trials.request_rate,
            arrival=trials.arrival,
            burstiness=trials.burstiness,
            max_in_flight_requests=cap,
            duration_s=trials.max_duration_seconds,
            on_exhaustion=exhaustion,
        )
    if trials.kind == "historical":
        cap = trials.safety_cap if trials.safety_cap is not None else "unlimited"
        return HistoricalReplayConfig(
            time_scale=trials.time_scale,
            max_in_flight_requests=cap,
            duration_s=trials.max_duration_seconds,
            on_exhaustion=exhaustion,
        )
    if trials.kind == "fixed-active-sessions":
        return FixedActiveSessionsConfig(
            active_sessions=trials.active_sessions,
            max_in_flight_requests=trials.max_in_flight_requests,
            think_time=trials.think_time,
            context=trials.context,
            skip_first_turn=trials.skip_first_turn,
            max_request_turns=trials.max_request_turns,
            error_policy=trials.error_policy,
            ready_selection=trials.ready_selection,
            session_reselection_probability=trials.session_reselection_probability,
            duration_s=trials.max_duration_seconds,
            on_exhaustion=trials.on_exhaustion,
        )
    if trials.kind == "session-request-rate":
        return SessionRequestRateConfig(
            request_rate=trials.request_rate,
            arrival=trials.arrival,
            burstiness=trials.burstiness,
            max_active_sessions=trials.max_active_sessions,
            max_in_flight_requests=trials.max_in_flight_requests,
            think_time=trials.think_time,
            context=trials.context,
            skip_first_turn=trials.skip_first_turn,
            max_request_turns=trials.max_request_turns,
            error_policy=trials.error_policy,
            ready_selection=trials.ready_selection,
            session_reselection_probability=trials.session_reselection_probability,
            session_admission=trials.session_admission,
            duration_s=trials.max_duration_seconds,
            on_exhaustion=trials.on_exhaustion,
        )
    raise TypeError(f"unsupported trial planner config: {type(trials).__name__}")


def private_component_manifest(
    workload: SchedulingWorkload,
    trials: TrialPlannerPluginConfig,
    warmup: WarmupPlannerPluginConfig | None,
) -> tuple[Mapping[str, object], ...]:
    """Return bounded identities for Components owned by the Workload Plugin."""

    if isinstance(workload, FixedConcurrencyConfig):
        arrival = {
            "kind": "arrival-policy",
            "plugin": "capacity",
            "config": {"limit": workload.concurrency},
        }
        admission = {"kind": "admission-policy", "plugin": "always-admit", "config": {}}
        session = ()
    elif isinstance(workload, RequestRateConfig):
        arrival = {
            "kind": "arrival-policy",
            "plugin": workload.arrival.value,
            "config": {"rate": workload.request_rate, "burstiness": workload.burstiness},
        }
        admission = {"kind": "admission-policy", "plugin": "always-admit", "config": {}}
        session = ()
    elif isinstance(workload, HistoricalReplayConfig):
        arrival = {
            "kind": "arrival-policy",
            "plugin": "historical",
            "config": {"time_scale": workload.time_scale},
        }
        admission = {"kind": "admission-policy", "plugin": "always-admit", "config": {}}
        session = ()
    elif isinstance(workload, FixedActiveSessionsConfig):
        arrival = {
            "kind": "arrival-policy",
            "plugin": "capacity",
            "config": {"limit": workload.active_sessions},
        }
        admission = {"kind": "admission-policy", "plugin": "not-applicable", "config": {}}
        session = (
            {
                "kind": "ready-selection-policy",
                "plugin": workload.ready_selection.value,
                "config": {
                    "session_reselection_probability": workload.session_reselection_probability
                },
            },
            {
                "kind": "think-time-policy",
                "plugin": workload.think_time.kind,
                "config": workload.think_time.model_dump(mode="json"),
            },
            {
                "kind": "context-policy",
                "plugin": workload.context.kind,
                "config": workload.context.model_dump(mode="json"),
            },
            {"kind": "error-policy", "plugin": workload.error_policy.value, "config": {}},
        )
    else:
        assert isinstance(workload, SessionRequestRateConfig)
        arrival = {
            "kind": "arrival-policy",
            "plugin": workload.arrival.value,
            "config": {"rate": workload.request_rate, "burstiness": workload.burstiness},
        }
        admission = {
            "kind": "admission-policy",
            "plugin": workload.session_admission.kind,
            "config": workload.session_admission.model_dump(mode="json"),
        }
        session = (
            {
                "kind": "ready-selection-policy",
                "plugin": workload.ready_selection.value,
                "config": {
                    "session_reselection_probability": workload.session_reselection_probability
                },
            },
            {
                "kind": "think-time-policy",
                "plugin": workload.think_time.kind,
                "config": workload.think_time.model_dump(mode="json"),
            },
            {
                "kind": "context-policy",
                "plugin": workload.context.kind,
                "config": workload.context.model_dump(mode="json"),
            },
            {"kind": "error-policy", "plugin": workload.error_policy.value, "config": {}},
        )
    return (
        {
            "kind": "workload-controller",
            "plugin": workload.kind,
            "config": {"kind": workload.kind},
        },
        arrival,
        admission,
        *session,
        {
            "kind": "trial-planner",
            "plugin": trials.kind,
            "config": trials.model_dump(mode="json", exclude={"kind"}),
        },
        {
            "kind": "warmup-planner",
            "plugin": "disabled" if warmup is None else warmup.kind,
            "config": {} if warmup is None else warmup.model_dump(mode="json", exclude={"kind"}),
        },
    )


@dataclass(frozen=True, slots=True)
class SelectionCompilation:
    """Chassis-owned Selection contract produced by one Plugin instance."""

    config: SelectionConfigModel

    def __post_init__(self) -> None:
        object.__setattr__(self, "config", SelectionConfigModel.model_validate(self.config))


@dataclass(frozen=True, slots=True)
class ProtocolProvider:
    """Complete wire capability supplied by one Protocol Plugin."""

    target: TargetConfig
    capabilities: Mapping[str, object]
    client_builder: Callable[..., object]
    input_validator: Callable[[object], None] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "capabilities", copy_value(self.capabilities, frozen=True))

    def build_client(
        self, *, max_connections: int, api_key: str = "", api_key_selector: object | None = None
    ):
        return self.client_builder(
            self.target,
            max_connections=max_connections,
            api_key=api_key,
            api_key_selector=api_key_selector,
        )


@dataclass(frozen=True, slots=True)
class ExporterDefinition:
    """Runtime render functions for one Exporter Plugin."""

    trial_renderer: Callable[..., object]
    comparison_renderer: Callable[..., object] | None = None


@dataclass(frozen=True, slots=True)
class ReporterDefinition:
    """Runtime render function for one Reporter Plugin."""

    renderer: Callable[..., object]

    def __call__(self, result, config=None):
        return self.renderer(result, config)


@dataclass(frozen=True, slots=True)
class SinkDefinition:
    """Runtime sink builder for one Result Sink Plugin."""

    builder: Callable[..., object]

    def __call__(self, runtime_config):
        return self.builder(runtime_config)


@dataclass(frozen=True, slots=True)
class TelemetryDefinition:
    """Catalog contribution: build an extra sink for the Chassis TelemetryCollector."""

    build_sink: Callable[[], object]


@dataclass(frozen=True, slots=True)
class AnalyzerDefinition:
    """Catalog contribution: read-only findings over persisted baselines/projections."""

    analyze: Callable[..., object]


CANONICAL_CONTRACT_TYPES = {
    "dataset": DatasetProvider,
    "workload": WorkloadCompilation,
    "selection": SelectionCompilation,
    "protocol": ProtocolProvider,
    "exporter": ExporterDefinition,
    "reporter": ReporterDefinition,
    "result-sink": SinkDefinition,
    "telemetry": TelemetryDefinition,
    "analyzer": AnalyzerDefinition,
    "client-health": ClientHealthContract,
    "target-diagnostics": TargetDiagnosticsContract,
    "host-telemetry": HostTelemetryContract,
}
