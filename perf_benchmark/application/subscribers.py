from __future__ import annotations

from dataclasses import dataclass

from perf_benchmark.core.events import RunPhase
from perf_benchmark.core.plugins import PluginBinding, PluginRegistry
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.results.reducer import OnlineMetricsReducer
from perf_benchmark.results.schema import CURRENT_SCHEMA_VERSION


@dataclass(frozen=True, slots=True)
class SubscriberDefinition:
    delivery: str
    criticality: str
    factory: object


SUBSCRIBERS = PluginRegistry[SubscriberDefinition]("event-subscriber")


SUBSCRIBERS.register(
    "online-metrics",
    SubscriberDefinition("synchronous", "critical", lambda reducer, _store, _state: reducer.feed),
)
SUBSCRIBERS.register(
    "sqlite-result-store",
    SubscriberDefinition(
        "bounded-backpressure", "critical", lambda _reducer, store, _state: store.handle_event
    ),
    version=str(CURRENT_SCHEMA_VERSION),
)
SUBSCRIBERS.register(
    "first-turn-state",
    SubscriberDefinition(
        "warmup-synchronous",
        "critical",
        lambda _reducer, _store, state: None if state is None else state.capture,
    ),
)


def build_event_publisher(
    reducer: OnlineMetricsReducer,
    store,
    first_turn_state,
    *,
    default_phase: RunPhase,
    plugins=(),
) -> EventPublisher:
    sinks = []
    for spec in plugins or subscriber_plugins(first_turn_state is not None):
        sink = spec.factory.factory(reducer, store, first_turn_state)
        if sink is None:
            continue
        sinks.append(sink)
    return EventPublisher(
        sinks[0],
        critical_sinks=tuple(sinks[1:]),
        default_phase=default_phase,
    )


def configured_subscriber_bindings(*, include_first_turn: bool) -> tuple[PluginBinding, ...]:
    return tuple(
        PluginBinding(
            category=spec.category,
            name=spec.name,
            version=spec.version,
            config={"delivery": spec.factory.delivery},
            capabilities={"criticality": spec.factory.criticality},
            order=order,
            criticality=spec.factory.criticality,
            factory=spec.factory,
        )
        for order, spec in enumerate(subscriber_plugins(include_first_turn))
    )


def subscriber_plugins(include_first_turn: bool):
    names = ["online-metrics", "sqlite-result-store"]
    if include_first_turn:
        names.insert(1, "first-turn-state")
    return tuple(SUBSCRIBERS.resolve(name) for name in names)
